import struct

import pytest

from hbdsp.fake import FakeBus
from hbdsp import protocol as P

A = 0x6F


def set_filter(bus, path, ch, stage, ftype, f, q, g):
    bus.write_i2c_block_data(A, P.REG_SET_FILTER, list(struct.pack("<BBBBfff", path, ch, stage, ftype, f, q, g)))


def status(bus):
    return bus.read_i2c_block_data(A, P.REG_STATUS, 1)[0]


def test_dac8xhd_config():
    bus = FakeBus("dac8xhd")
    assert bus.read_i2c_block_data(A, P.REG_DSP_CONFIG, 8) == [8, 2, 20, 8, 32, 6, 8, 0x0F]


def test_assenta_config():
    cfg = FakeBus("assenta").read_i2c_block_data(A, P.REG_DSP_CONFIG, 8)
    assert cfg[0] == 2 and cfg[7] == 0


def test_fake_refuses_over_pool():
    bus = FakeBus("dac8xhd")
    n = 0
    for path in (0, 1):
        for ch in range(8):
            for st in range(20):
                if n < 160:
                    set_filter(bus, path, ch, st, P.FILTER_TYPES["PEQ"], 1000, 1, 1)
                    n += 1
    assert status(bus) & P.ST_REFUSED == 0
    set_filter(bus, 1, 7, 19, P.FILTER_TYPES["PEQ"], 1000, 1, 1)
    assert status(bus) & P.ST_REFUSED


def test_assenta_takes_values_unchecked():
    # AssentaDSP's firmware checks no filter values and reports nothing:
    # the client has to check ranges itself
    bus = FakeBus("assenta")
    set_filter(bus, 0, 0, 0, P.FILTER_TYPES["PEQ"], 1000, 1, 45)
    assert status(bus) == 0x01
    bus.write_i2c_block_data(A, P.REG_GET_FILTER, [0, 0, 0])
    assert struct.unpack("<f", bytes(bus.read_i2c_block_data(A, P.REG_GET_FILTER, 13)[9:13]))[0] == 45


def test_crossmix_readback():
    bus = FakeBus("dac8xhd")
    bus.write_i2c_block_data(A, P.REG_SET_CROSSMIX, list(struct.pack("<BBf", 4, 0, 1.0)))
    bus.write_i2c_block_data(A, P.REG_GET_CROSSMIX, [4])
    row = struct.unpack("<8f", bytes(bus.read_i2c_block_data(A, P.REG_GET_CROSSMIX, 32)))
    assert row[0] == 1.0 and row[4] == 1.0 and sum(row) == 2.0
    bus.write_i2c_block_data(A, P.REG_SET_CROSSMIX, list(struct.pack("<BBf", 4, 1, 0.5)))
    assert status(bus) & P.ST_REFUSED


def test_fail_next():
    bus = FakeBus("dac8xhd")
    bus.fail_next(1)
    with pytest.raises(OSError) as e:
        status(bus)
    assert e.value.errno == 121
    assert status(bus) & P.ST_READY
