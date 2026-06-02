"""
Tests for AudioClassifier — category mapping, consensus logic.
No YAMNet model required (mocked inference).
"""

import pytest
from unittest.mock import MagicMock, patch
import numpy as np

import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'hub'))

from audio.classifier import (
    AudioClassifier, ClassificationResult,
    CATEGORY_ZIPPER, CATEGORY_THREAT, CATEGORY_NEUTRAL,
    CATEGORY_HUMAN, CATEGORY_UNKNOWN,
    _CLASS_CATEGORY_MAP,
)


@pytest.fixture
def classifier():
    """Create a classifier with mocked TFLite."""
    c = AudioClassifier(
        model_path="/fake/model.tflite",
        labels_path="/fake/labels.csv",
        confidence_threshold=0.60,
        zipper_threshold=0.50,
        consensus_frames=3,
        consensus_window=4,
    )
    return c


class TestCategoryMapping:
    def test_zipper_is_mapped(self):
        assert _CLASS_CATEGORY_MAP["Zipper (clothing)"] == CATEGORY_ZIPPER

    def test_footsteps_is_threat(self):
        assert _CLASS_CATEGORY_MAP["Walk, footsteps"] == CATEGORY_THREAT

    def test_wind_is_neutral(self):
        assert _CLASS_CATEGORY_MAP["Wind"] == CATEGORY_NEUTRAL

    def test_speech_is_human(self):
        assert _CLASS_CATEGORY_MAP["Speech"] == CATEGORY_HUMAN

    def test_snoring_is_human(self):
        assert _CLASS_CATEGORY_MAP["Snoring"] == CATEGORY_HUMAN

    def test_cough_is_human(self):
        assert _CLASS_CATEGORY_MAP["Cough"] == CATEGORY_HUMAN


class TestConsensusLogic:
    def test_no_consensus_initially(self, classifier):
        assert classifier.has_consensus(CATEGORY_ZIPPER) is False
        assert classifier.has_consensus(CATEGORY_THREAT) is False

    def test_consensus_after_three_detections(self, classifier):
        """3 out of 4 zipper detections → consensus."""
        classifier._recent_categories.append(CATEGORY_ZIPPER)
        classifier._recent_categories.append(CATEGORY_ZIPPER)
        classifier._recent_categories.append(CATEGORY_ZIPPER)
        assert classifier.has_consensus(CATEGORY_ZIPPER) is True

    def test_no_consensus_with_only_two(self, classifier):
        """2 out of 4 detections → no consensus."""
        classifier._recent_categories.append(CATEGORY_ZIPPER)
        classifier._recent_categories.append(CATEGORY_UNKNOWN)
        classifier._recent_categories.append(CATEGORY_ZIPPER)
        assert classifier.has_consensus(CATEGORY_ZIPPER) is False

    def test_consensus_window_sliding(self, classifier):
        """Old detections fall out of the window."""
        for _ in range(3):
            classifier._recent_categories.append(CATEGORY_THREAT)
        assert classifier.has_consensus(CATEGORY_THREAT) is True

        # Add neutral — pushes oldest threat out
        classifier._recent_categories.append(CATEGORY_NEUTRAL)
        # Now: threat, threat, threat, neutral → window is 4, still 3 threats
        assert classifier.has_consensus(CATEGORY_THREAT) is True

        classifier._recent_categories.append(CATEGORY_NEUTRAL)
        # Now: threat, threat, neutral, neutral → only 2 threats
        assert classifier.has_consensus(CATEGORY_THREAT) is False

    def test_reset_consensus(self, classifier):
        for _ in range(3):
            classifier._recent_categories.append(CATEGORY_ZIPPER)
        assert classifier.has_consensus(CATEGORY_ZIPPER) is True

        classifier.reset_consensus()
        assert classifier.has_consensus(CATEGORY_ZIPPER) is False

    def test_mixed_categories(self, classifier):
        """Only the asked-about category counts."""
        classifier._recent_categories.append(CATEGORY_ZIPPER)
        classifier._recent_categories.append(CATEGORY_THREAT)
        classifier._recent_categories.append(CATEGORY_ZIPPER)
        classifier._recent_categories.append(CATEGORY_ZIPPER)
        assert classifier.has_consensus(CATEGORY_ZIPPER) is True
        assert classifier.has_consensus(CATEGORY_THREAT) is False


class TestClassificationResult:
    def test_default_result(self):
        r = ClassificationResult()
        assert r.top_class == ""
        assert r.confidence == 0.0
        assert r.category == CATEGORY_UNKNOWN
        assert r.is_zipper is False

    def test_result_with_values(self):
        r = ClassificationResult(
            top_class="Zipper (clothing)",
            confidence=0.85,
            category=CATEGORY_ZIPPER,
            is_zipper=True,
        )
        assert r.is_zipper is True
        assert r.confidence == 0.85


class TestClassifierNotLoaded:
    def test_classify_returns_empty_when_not_loaded(self, classifier):
        frame = np.zeros(15360, dtype=np.float32)
        result = classifier.classify(frame)
        assert result.top_class == ""
        assert result.confidence == 0.0

    def test_is_loaded_false_initially(self, classifier):
        assert classifier.is_loaded is False
