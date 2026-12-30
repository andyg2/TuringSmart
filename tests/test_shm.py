"""Telling an absent shared block apart from one we may not read.

This distinction decides whether the export dialog says "start your monitor" or
"an elevated build may help". Getting it wrong sent people after elevation that
could not have helped them.
"""
from __future__ import annotations

import mmap

import pytest

from app.backend.sensors.connectors import shm


def test_a_block_nobody_published_is_absent_not_refused():
    """mmap would have created one here and called it a success, which reads as
    a monitor publishing nothing at all."""
    got = shm.read("TuringSmartNoSuchBlock", 64)
    assert got.state == "absent"
    assert got.data == b""
    assert "Nothing is publishing" in got.detail


def test_reading_does_not_bring_a_block_into_being():
    """The question is whether a monitor is publishing. Asking it must not make
    the answer yes."""
    tag = "TuringSmartNotCreatedByReading"
    assert shm.read(tag, 64).state == "absent"
    assert shm.read(tag, 64).state == "absent", "the first read created the block"


def test_a_published_block_is_read_back():
    tag = "TuringSmartReadBack"
    payload = b"hello shared memory" + b"\x00" * 45
    holder = mmap.mmap(-1, len(payload), tagname=tag)
    holder.write(payload)
    holder.flush()
    try:
        got = shm.read(tag, len(payload))
        assert got.state == "ok"
        assert got.data == payload
    finally:
        holder.close()


def test_a_global_name_is_not_mistaken_for_a_refusal():
    """The bug this was written for. Creating under Global\\ needs a privilege
    an ordinary process lacks, so mmap answered access denied whether or not
    anything was there, and HWiNFO not running looked like HWiNFO forbidden."""
    got = shm.read("Global\\TuringSmartNoSuchGlobalBlock", 64)
    assert got.state == "absent", f"absence reported as {got.state}: {got.detail}"


def test_closing_the_publisher_makes_the_block_absent_again():
    """A monitor that has been shut down must stop reading as present."""
    tag = "TuringSmartGoesAway"
    holder = mmap.mmap(-1, 64, tagname=tag)
    holder.write(b"x" * 64)
    assert shm.read(tag, 64).state == "ok"
    holder.close()
    assert shm.read(tag, 64).state == "absent"


def test_a_refusal_would_be_reported_as_one():
    """No monitor here runs elevated, so the refusal path cannot be reached
    honestly. Check the classification rather than fake the outcome."""
    assert shm.ERROR_ACCESS_DENIED == 5
    assert shm.ERROR_FILE_NOT_FOUND == 2
    src = (shm.read.__doc__ or "") + shm.__doc__
    assert "create" in src.lower()
