"""A mesh made in a worker or read from a file comes with its bounds, so the
first box pick on a large drawing does not have to measure every object."""

import numpy as np

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core import tessellate


def test_bounds_survive_the_trip_through_bytes():
    mesh = tessellate.tessellate(g.make_box((1, 2, 3), 10, 20, 30))
    lo, hi = mesh.bounds()
    back = tessellate.mesh_from_bytes(tessellate.mesh_to_bytes(mesh))
    assert back._bounds is not None
    assert np.allclose(back._bounds[0], lo)
    assert np.allclose(back._bounds[1], hi)


def test_a_mesh_stored_without_bounds_still_measures_itself():
    mesh = tessellate.tessellate(g.make_box((0, 0, 0), 5, 5, 5))
    arrays = tessellate.mesh_to_arrays(mesh)
    del arrays["bounds"]
    back = tessellate.mesh_from_arrays(arrays)
    lo, hi = back.bounds()
    assert np.allclose(lo, 0) and np.allclose(hi, 5)


def test_the_quick_reader_reads_what_np_load_reads():
    import io
    arrays = {"empty": np.zeros((0, 3), np.float32),
              "flag": np.array(True),
              "ints": np.arange(12, dtype=np.int32).reshape(4, 3),
              "far": np.array([1e7, 2.5, -3.0])}
    data = tessellate.npz_bytes(arrays)
    quick = tessellate.npz_arrays(data)
    with np.load(io.BytesIO(data)) as slow:
        assert sorted(quick) == sorted(slow.files)
        for name in slow.files:
            assert quick[name].dtype == slow[name].dtype
            assert np.array_equal(quick[name], slow[name])
    quick["ints"][0, 0] = 99


def test_a_compressed_npz_is_left_to_np_load():
    import io
    buf = io.BytesIO()
    np.savez_compressed(buf, a=np.arange(5))
    assert tessellate.npz_arrays(buf.getvalue()) is None
    mesh = tessellate.tessellate(g.make_box((0, 0, 0), 1, 1, 1))
    buf = io.BytesIO()
    np.savez_compressed(buf, **tessellate.mesh_to_arrays(mesh))
    back = tessellate.mesh_from_bytes(buf.getvalue())
    assert len(back.triangles) == len(mesh.triangles)
