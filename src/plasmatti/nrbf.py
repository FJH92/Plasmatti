"""Reads the values out of data written in Microsoft's published ".NET Remoting: Binary Format" ([MS-NRBF]).

Agilent ICP Expert stores the parts of its worksheets (.esws) in this format. Only numbers, texts and the structure
that holds them are read, into plain Python objects: nothing named in the file is loaded or run."""
from __future__ import annotations

import datetime
import struct


class NrbfError(ValueError):
    """The data do not follow the format, or use a part of it that Plasmatti does not read."""


class Record(dict):
    """The members of one stored object, {name: value}, with the name of its class in `kind`."""
    __slots__ = ('kind',)

    def __init__(self, kind):
        super().__init__()
        self.kind = kind


class _Reference:
    __slots__ = ('target',)

    def __init__(self, target):
        self.target = target


class _Nulls:
    __slots__ = ('count',)

    def __init__(self, count):
        self.count = count


# primitive types of the format: number -> (struct code, size)
_FIXED = {2: ('B', 1), 6: ('d', 8), 7: ('h', 2), 8: ('i', 4), 9: ('q', 8), 10: ('b', 1), 11: ('f', 4), 14: ('H', 2),
          15: ('I', 4), 16: ('Q', 8)}
_END = object()


class _Reader:
    def __init__(self, data):
        self.data, self.at = data, 0
        self.objects, self.classes = {}, {}

    def take(self, n):
        if n < 0 or self.at + n > len(self.data):
            raise NrbfError('The data end too early.')
        part = self.data[self.at:self.at + n]
        self.at += n
        return part

    def number(self, code, size):
        return struct.unpack('<' + code, self.take(size))[0]

    def byte(self):
        return self.take(1)[0]

    def int32(self):
        return self.number('i', 4)

    def text(self):
        length = shift = 0
        while True:
            b = self.byte()
            length |= (b & 0x7F) << shift
            if not b & 0x80:
                break
            shift += 7
            if shift > 28:
                raise NrbfError('A text has an impossible length.')
        return self.take(length).decode('utf-8', errors='replace')

    def primitive(self, kind):
        if kind == 1:
            return bool(self.byte())
        if kind in _FIXED:
            return self.number(*_FIXED[kind])
        if kind == 3:                                       # one character in UTF-8
            first = self.byte()
            extra = 0 if first < 0x80 else 1 if first < 0xE0 else 2 if first < 0xF0 else 3
            return (bytes([first]) + self.take(extra)).decode('utf-8', errors='replace')
        if kind in (5, 18):                                 # a decimal number or a text, both written as a text
            return self.text()
        if kind == 12:
            return self.number('q', 8)
        if kind == 13:                                      # date and time: 100 ns steps since the year 1, two bits of zone
            ticks = self.number('Q', 8) & 0x3FFFFFFFFFFFFFFF
            try:
                return datetime.datetime(1, 1, 1) + datetime.timedelta(microseconds=ticks // 10)
            except OverflowError:
                return None
        if kind == 17:
            return None
        raise NrbfError(f'Unknown primitive type {kind}.')

    def class_info(self):
        object_id, name, count = self.int32(), self.text(), self.int32()
        if not 0 <= count <= 10000:
            raise NrbfError('A class has an impossible number of members.')
        return object_id, name, [self.text() for _ in range(count)]

    def type_info(self, count):
        kinds = [self.byte() for _ in range(count)]
        out = []
        for k in kinds:
            if k in (0, 7):                                 # a primitive, or an array of primitives
                out.append((k, self.byte()))
            elif k == 3:
                self.text()
                out.append((k, None))
            elif k == 4:
                self.text()
                self.int32()
                out.append((k, None))
            elif k in (1, 2, 5, 6):
                out.append((k, None))
            else:
                raise NrbfError(f'Unknown member type {k}.')
        return out

    def members(self, object_id, name, names, types):
        record = Record(name)
        self.objects[object_id] = record
        for member, (kind, primitive) in zip(names, types):
            record[member] = self.primitive(primitive) if kind == 0 else self.value()
        return record

    def value(self):
        """The next value: an object, a text, an array, a reference or nothing."""
        while True:
            got = self.record()
            if got is _END:
                raise NrbfError('The data end too early.')
            if got is not None:
                return None if isinstance(got, _Nulls) else got

    def items(self, count, primitive=None):
        if not 0 <= count <= len(self.data):
            raise NrbfError('A list has an impossible length.')
        if primitive is not None:
            if primitive in _FIXED:
                code, size = _FIXED[primitive]
                return list(struct.unpack(f'<{count}{code}', self.take(count * size)))
            return [self.primitive(primitive) for _ in range(count)]
        out = []
        while len(out) < count:
            got = self.record()
            if got is _END:
                raise NrbfError('The data end too early.')
            if got is None:
                continue
            if isinstance(got, _Nulls) and got.count > count - len(out):
                raise NrbfError('A list has an impossible length.')
            out.extend([None] * got.count if isinstance(got, _Nulls) else [got])
        return out

    def record(self):
        kind = self.byte()
        if kind == 0:                                       # header
            self.take(16)
            return None
        if kind == 1:                                       # an object of a class described before
            object_id, described = self.int32(), self.int32()
            if described not in self.classes:
                raise NrbfError('An object refers to a class that is not described.')
            return self.members(object_id, *self.classes[described])
        if kind in (4, 5):                                  # an object with the description of its class
            object_id, name, names = self.class_info()
            types = self.type_info(len(names))
            if kind == 5:
                self.int32()
            self.classes[object_id] = (name, names, types)
            return self.members(object_id, name, names, types)
        if kind == 6:
            object_id = self.int32()
            self.objects[object_id] = text = self.text()
            return text
        if kind == 7:                                       # an array of any shape
            object_id, shape, rank = self.int32(), self.byte(), self.int32()
            if not 1 <= rank <= 32:
                raise NrbfError('An array has an impossible number of dimensions.')
            lengths = [self.int32() for _ in range(rank)]
            if shape in (3, 4, 5):
                self.take(4 * rank)
            total = 1
            for n in lengths:
                total *= n
            (item, primitive), = self.type_info(1)
            self.objects[object_id] = out = []
            out.extend(self.items(total, primitive if item == 0 else None))
            return out
        if kind == 8:
            return self.primitive(self.byte())
        if kind == 9:
            return _Reference(self.int32())
        if kind == 10:
            return _Nulls(1)
        if kind == 11:
            return _END
        if kind == 12:                                      # the name of a library: read over
            self.int32()
            self.text()
            return None
        if kind == 13:
            return _Nulls(self.byte())
        if kind == 14:
            return _Nulls(self.int32())
        if kind in (15, 16, 17):
            object_id, count = self.int32(), self.int32()
            primitive = self.byte() if kind == 15 else None
            self.objects[object_id] = out = []
            out.extend(self.items(count, primitive))
            return out
        raise NrbfError(f'Record type {kind} is not read.')


def read(data):
    """The first object in the data, with every reference replaced by the object it points to."""
    reader = _Reader(data)
    if len(data) < 17 or data[0] != 0:
        raise NrbfError('This is not data in the .NET binary format.')
    reader.at = 1
    root_id = reader.int32()
    reader.take(12)
    while reader.record() is not _END:
        pass

    def follow(value):
        seen = 0
        while isinstance(value, _Reference):
            if value.target not in reader.objects or seen > 100:
                raise NrbfError('A reference points to nothing.')
            value, seen = reader.objects[value.target], seen + 1
        return value
    for value in list(reader.objects.values()):
        if isinstance(value, Record):
            for name, item in value.items():
                value[name] = follow(item)
        elif isinstance(value, list) and any(isinstance(x, _Reference) for x in value):
            value[:] = [follow(x) for x in value]
    if root_id not in reader.objects:
        raise NrbfError('The first object is missing.')
    return reader.objects[root_id]
