"""Convert complete paired pose archives to Studio's 17-point world coordinates."""

from io import BytesIO
from zipfile import BadZipFile, ZipFile


def _check(valid):
    if not valid:
        raise ValueError("invalid_pair")


def _arrays(blob, names):
    import numpy as np

    try:
        with ZipFile(BytesIO(blob)) as archive:
            members = archive.namelist()
            _check(len(members) == len(set(members)))
            arrays = {}
            for name in names:
                with archive.open(name + ".npy") as member:
                    arrays[name] = np.lib.format.read_array(member, allow_pickle=False)
            return arrays
    except (BadZipFile, KeyError, ValueError, EOFError, OSError, TypeError):
        raise ValueError("invalid_pair") from None


def _validate(array, shape):
    import numpy as np

    _check(isinstance(array, np.ndarray) and array.shape == shape)
    _check(array.dtype.kind == "f" and np.isfinite(array).all())


def read_pair(blob: bytes, samples: int):
    import numpy as np

    _check(type(samples) is int and samples > 0)
    data = _arrays(blob, ("t0", "ok0", "network0", "t1", "ok1", "network1"))
    for actor in range(2):
        start = data[f"t{actor}"]
        ok = data[f"ok{actor}"]
        _check(start.shape == () and start.dtype.kind in "iu" and start == 0)
        _check(ok.shape == (samples,) and ok.dtype.kind == "b" and ok.all())
        _validate(data[f"network{actor}"], (samples, 16, 3))
    return np.stack((data["network0"], data["network1"]))


def read_prediction(blob: bytes, samples: int, first: int):
    """The cut is a track sample index, independent of the movie frame rate."""
    import numpy as np

    _check(type(samples) is int and type(first) is int and 0 < first < samples)
    data = _arrays(blob, ("poses", "reference"))
    poses, source = data["poses"], data["reference"]
    for array in (poses, source):
        _validate(array, (2, samples, 16, 3))
    _check(np.array_equal(poses[:, :first], source[:, :first]))
    _check(not np.allclose(poses[:, first:], source[:, first:]))
    return poses


def studio_rig(pair):
    import numpy as np

    _check(isinstance(pair, np.ndarray) and pair.ndim == 4 and pair.shape[1] > 0)
    _validate(pair, (2, pair.shape[1], 16, 3))
    order = [1, 0, 2, 3, 4, 5, 6, 7, 8, 9, 10, 12, 13, 14, 11, 15]
    with np.errstate(over="ignore", invalid="ignore"):
        points = pair.astype(float, copy=False)
        hip = points[:, :, 8:9] * 0.5 + points[:, :, 12:13] * 0.5
        rig = np.concatenate((hip, points[:, :, order]), axis=2)
        world = (rig[..., [0, 2, 1]] * [1, 1, -1]).round(7)
    _check(np.isfinite(world).all())
    return world.tolist()
