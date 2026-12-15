"""Synthetic point clouds shared by the alignment and comparison tests."""

import numpy as np

from models import RoomModel


def sample_room(seed):
    """Independently sample a floor, two adjoining walls and an off-centre cabinet."""
    rng = np.random.default_rng(seed)
    patches = [
        ((0, 0, 0), (7, 0, 4)),       # floor
        ((0, 0, 0), (0, 3, 4)),       # short wall
        ((0, 0, 0), (7, 3, 0)),       # long wall
        ((4, 0, 2), (4, 1.6, 3)),     # side of cabinet
        ((4, 1.6, 2), (5, 1.6, 3)),   # top of cabinet
    ]
    return np.vstack([rng.uniform(low, high, (300, 3)) for low, high in patches])


def model(points):
    return RoomModel(points=points.tolist())
