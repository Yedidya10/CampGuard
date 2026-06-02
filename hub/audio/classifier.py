"""
Audio Classifier — YAMNet-based Sound Classification
=====================================================
Uses TensorFlow Lite YAMNet model to classify 960 ms audio frames
into threat categories relevant to camping security.

Key class: YAMNet #372 "Zipper (clothing)" — detects tent zipper sounds.

Usage:
    classifier = AudioClassifier()
    classifier.load()
    result = classifier.classify(audio_frame)  # float32 array, 15360 samples
    print(result.category, result.top_class, result.confidence)
"""

import os
import csv
import logging
from dataclasses import dataclass, field
from typing import List, Optional
from collections import deque

import numpy as np

logger = logging.getLogger(__name__)

try:
    import tflite_runtime.interpreter as tflite
    _HAS_TFLITE = True
except ImportError:
    try:
        import tensorflow.lite as tflite
        _HAS_TFLITE = True
    except ImportError:
        _HAS_TFLITE = False
        logger.warning("TFLite not available — AudioClassifier will run in stub mode")


# ─── Threat Categories ───────────────────────────────────────────────────────

CATEGORY_ZIPPER = "zipper"
CATEGORY_THREAT = "threat"
CATEGORY_HUMAN = "human_presence"
CATEGORY_NEUTRAL = "neutral"
CATEGORY_UNKNOWN = "unknown"

# YAMNet class names → CampGuard categories
_CLASS_CATEGORY_MAP = {
    # Zipper (special handling)
    "Zipper (clothing)": CATEGORY_ZIPPER,

    # Threat sounds (intrusion indicators)
    "Walk, footsteps": CATEGORY_THREAT,
    "Run": CATEGORY_THREAT,
    "Shuffling": CATEGORY_THREAT,
    "Scissors": CATEGORY_THREAT,
    "Tap": CATEGORY_THREAT,
    "Knock": CATEGORY_THREAT,
    "Scrape": CATEGORY_THREAT,
    "Filing (rasp)": CATEGORY_THREAT,
    "Slam": CATEGORY_THREAT,

    # Human presence (could be resident or intruder)
    "Speech": CATEGORY_HUMAN,
    "Male speech, man speaking": CATEGORY_HUMAN,
    "Female speech, woman speaking": CATEGORY_HUMAN,
    "Conversation": CATEGORY_HUMAN,
    "Whispering": CATEGORY_HUMAN,
    "Breathing": CATEGORY_HUMAN,
    "Cough": CATEGORY_HUMAN,
    "Sneeze": CATEGORY_HUMAN,
    "Snoring": CATEGORY_HUMAN,

    # Neutral (environment)
    "Wind": CATEGORY_NEUTRAL,
    "Wind noise (microphone)": CATEGORY_NEUTRAL,
    "Rain": CATEGORY_NEUTRAL,
    "Rain on surface": CATEGORY_NEUTRAL,
    "Raindrop": CATEGORY_NEUTRAL,
    "Thunder": CATEGORY_NEUTRAL,
    "Bird": CATEGORY_NEUTRAL,
    "Bird vocalization, bird call, bird song": CATEGORY_NEUTRAL,
    "Insect": CATEGORY_NEUTRAL,
    "Cricket": CATEGORY_NEUTRAL,
    "Frog": CATEGORY_NEUTRAL,
    "Rustling leaves": CATEGORY_NEUTRAL,
    "Silence": CATEGORY_NEUTRAL,
}


@dataclass
class ClassificationResult:
    """Result of a single audio frame classification."""
    top_class: str = ""
    top_class_index: int = -1
    confidence: float = 0.0
    category: str = CATEGORY_UNKNOWN
    is_zipper: bool = False
    top_5: list = field(default_factory=list)  # [(class_name, score), ...]


# ─── Classifier ──────────────────────────────────────────────────────────────

class AudioClassifier:
    """YAMNet-based audio classifier with threat category mapping."""

    def __init__(self, model_path: str = None, labels_path: str = None,
                 confidence_threshold: float = 0.60,
                 zipper_threshold: float = 0.50,
                 consensus_frames: int = 3,
                 consensus_window: int = 4):
        from hub.config import YAMNET_MODEL_PATH, YAMNET_LABELS_PATH
        self._model_path = model_path or YAMNET_MODEL_PATH
        self._labels_path = labels_path or YAMNET_LABELS_PATH
        self._confidence_threshold = confidence_threshold
        self._zipper_threshold = zipper_threshold
        self._consensus_frames = consensus_frames
        self._consensus_window = consensus_window

        self._interpreter = None
        self._labels: List[str] = []
        self._loaded = False

        # Consensus tracking: recent classification categories
        self._recent_categories: deque = deque(maxlen=consensus_window)

    def load(self) -> bool:
        """Load the YAMNet TFLite model and class labels.

        Returns:
            True if loaded successfully, False otherwise.
        """
        if not _HAS_TFLITE:
            logger.warning("TFLite not available — classifier disabled")
            return False

        if not os.path.isfile(self._model_path):
            logger.error("YAMNet model not found: %s", self._model_path)
            logger.info("Download from: https://tfhub.dev/google/lite-model/yamnet/tflite/1")
            return False

        if not os.path.isfile(self._labels_path):
            logger.error("YAMNet labels not found: %s", self._labels_path)
            return False

        try:
            self._interpreter = tflite.Interpreter(model_path=self._model_path)
            self._interpreter.allocate_tensors()
            self._labels = self._load_labels()
            self._loaded = True
            logger.info("AudioClassifier loaded: %d classes, model=%s",
                        len(self._labels), self._model_path)
            return True
        except Exception as e:
            logger.error("Failed to load YAMNet: %s", e)
            return False

    def classify(self, audio_frame: np.ndarray) -> ClassificationResult:
        """Classify a single audio frame.

        Args:
            audio_frame: float32 numpy array of 16 kHz mono audio.
                         Expected shape: (15360,) for 960ms at 16kHz.

        Returns:
            ClassificationResult with top class, confidence, and category.
        """
        result = ClassificationResult()

        if not self._loaded:
            return result

        # Ensure correct dtype and shape
        if audio_frame.dtype != np.float32:
            audio_frame = audio_frame.astype(np.float32)
        if audio_frame.ndim != 1:
            audio_frame = audio_frame.flatten()

        try:
            input_details = self._interpreter.get_input_details()
            output_details = self._interpreter.get_output_details()

            self._interpreter.resize_tensor_input(input_details[0]['index'], audio_frame.shape)
            self._interpreter.allocate_tensors()
            self._interpreter.set_tensor(input_details[0]['index'], audio_frame)
            self._interpreter.invoke()

            # YAMNet outputs: [scores, embeddings, spectrogram]
            scores = self._interpreter.get_tensor(output_details[0]['index'])

            # Average scores across all time frames
            if scores.ndim > 1:
                mean_scores = scores.mean(axis=0)
            else:
                mean_scores = scores

            # Get top-5
            top_indices = np.argsort(mean_scores)[::-1][:5]
            result.top_5 = [
                (self._labels[i] if i < len(self._labels) else f"class_{i}",
                 float(mean_scores[i]))
                for i in top_indices
            ]

            # Top class
            top_idx = top_indices[0]
            result.top_class_index = int(top_idx)
            result.top_class = self._labels[top_idx] if top_idx < len(self._labels) else f"class_{top_idx}"
            result.confidence = float(mean_scores[top_idx])

            # Map to category
            result.category = _CLASS_CATEGORY_MAP.get(result.top_class, CATEGORY_UNKNOWN)

            # Special zipper check (use lower threshold)
            from hub.config import YAMNET_ZIPPER_CLASS
            zipper_score = float(mean_scores[YAMNET_ZIPPER_CLASS]) if YAMNET_ZIPPER_CLASS < len(mean_scores) else 0
            if zipper_score >= self._zipper_threshold:
                result.is_zipper = True
                result.category = CATEGORY_ZIPPER
                logger.info("ZIPPER detected! score=%.3f", zipper_score)

            # Track for consensus
            if result.confidence >= self._confidence_threshold or result.is_zipper:
                self._recent_categories.append(result.category)
            else:
                self._recent_categories.append(CATEGORY_UNKNOWN)

        except Exception as e:
            logger.error("Classification error: %s", e)

        return result

    def has_consensus(self, category: str) -> bool:
        """Check if a category appears in at least consensus_frames of the
        last consensus_window classifications.

        Args:
            category: The category to check (e.g. CATEGORY_ZIPPER, CATEGORY_THREAT).

        Returns:
            True if consensus threshold is met.
        """
        if len(self._recent_categories) < self._consensus_frames:
            return False
        count = sum(1 for c in self._recent_categories if c == category)
        return count >= self._consensus_frames

    def reset_consensus(self):
        """Clear the consensus tracking window."""
        self._recent_categories.clear()

    @property
    def is_loaded(self) -> bool:
        return self._loaded

    def _load_labels(self) -> List[str]:
        """Load YAMNet class labels from CSV file."""
        labels = []
        with open(self._labels_path, "r") as f:
            reader = csv.reader(f)
            next(reader, None)  # skip header
            for row in reader:
                if len(row) >= 3:
                    labels.append(row[2])  # display_name column
        return labels
