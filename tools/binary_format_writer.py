"""Writes invented data in the .NET binary format ([MS-NRBF]), as far as the demo worksheet and the tests need it."""
import datetime
import struct


class Writer:
    """Writes dictionaries, lists, texts and numbers in the .NET binary format, as far as the demo and the tests need it."""
    def __init__(self):
        self.out, self.next_id = bytearray(), 1

    def text(self, t):
        b, n = t.encode('utf-8'), len(t.encode('utf-8'))
        while n > 127:
            self.out.append(n & 127 | 128)
            n >>= 7
        self.out.append(n)
        self.out += b

    def new_id(self):
        self.next_id += 1
        self.out += struct.pack('<i', self.next_id)

    def value(self, v):
        if v is None:
            self.out.append(10)
        elif isinstance(v, bool):
            self.out += bytes([8, 1, v])
        elif isinstance(v, int):
            self.out += bytes([8, 8]) + struct.pack('<i', v)
        elif isinstance(v, float):
            self.out += bytes([8, 6]) + struct.pack('<d', v)
        elif isinstance(v, datetime.datetime):
            self.out += bytes([8, 13]) + struct.pack('<Q', (v - datetime.datetime(1, 1, 1)) // datetime.timedelta(microseconds=1) * 10)
        elif isinstance(v, str):
            self.out.append(6)
            self.new_id()
            self.text(v)
        elif isinstance(v, dict):
            self.out.append(5)
            self.new_id()
            self.text('Example.Record')
            self.out += struct.pack('<i', len(v))
            for name in v:
                self.text(name)
            self.out += bytes([2] * len(v)) + struct.pack('<i', 1)
            for item in v.values():
                self.value(item)
        else:
            self.out.append(16)
            self.new_id()
            self.out += struct.pack('<i', len(v))
            for item in v:
                self.value(item)


def stored(value):
    """One value with everything in it, as the bytes of one part of a worksheet."""
    w = Writer()
    w.out.append(12)
    w.out += struct.pack('<i', 1)
    w.text('Example, Version=1.0.0.0')
    w.value(value)
    return b'\x00' + struct.pack('<iiii', 2, -1, 1, 0) + bytes(w.out) + b'\x0b'


def contents(names):
    """The list of its own parts that a worksheet holds ([Content_Types].xml)."""
    parts = ''.join(f'<Override PartName="/{n}" ContentType="text/plain" />' for n in names)
    return ('<?xml version="1.0" encoding="utf-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/'
            f'content-types">{parts}</Types>')
