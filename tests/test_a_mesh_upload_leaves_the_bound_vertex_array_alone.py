"""Uploading a batch mid-frame must not rebind another array's indices.

An element buffer binds into the vertex array that is bound. The grid's
Y axis is the last thing drawn before the objects, so its array was still
bound when orbiting built a new batch: the batch's index buffer landed in
the axis, and once the batch was retired the axis drew from address 0.
"""

import numpy as np

from blackbyrd3d.ui import viewport as vp


def test_index_buffers_go_up_with_no_vertex_array_bound(monkeypatch):
    bound = {"vao": 7}                    # the grid axis, left bound
    element_into = []
    names = iter(range(100, 200))
    monkeypatch.setattr(vp.GL, "glBindVertexArray",
                        lambda vao: bound.update(vao=vao))
    monkeypatch.setattr(vp.GL, "glGenBuffers", lambda n: next(names))
    monkeypatch.setattr(vp.GL, "glBufferData", lambda *a: None)

    def bind_buffer(target, buf):
        if target == vp.GL.GL_ELEMENT_ARRAY_BUFFER:
            element_into.append(bound["vao"])
    monkeypatch.setattr(vp.GL, "glBindBuffer", bind_buffer)

    buffers = vp._MeshBuffers.__new__(vp._MeshBuffers)
    buffers._buffers, buffers.nbytes = [], 0
    buffers._upload(vp.GL.GL_ELEMENT_ARRAY_BUFFER,
                    np.zeros(6, np.uint32))
    assert element_into == [0]
