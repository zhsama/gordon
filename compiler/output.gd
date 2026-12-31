var image: buf = buf(4096);
var offset: i64 = 0;

fn make_room(size: i64) {
    if writing_ir {
        flush_ir();
        if size <= len(image) {
            return;
        }
    }
    image = grow_to(image, offset + size);
}

fn byte(v: i64) {
    if offset == len(image) {
        make_room(1);
    }
    image[offset] = v;
    offset = offset + 1;
}

fn append(s: str) {
    let size = len(s);
    if offset + size > len(image) {
        make_room(size);
    }
    let out = image;
    let start = offset;
    var i = 0;
    while i < size {
        out[start + i] = s[i];
        i = i + 1;
    }
    offset = start + i;
}

fn emit_string(id: i64, big: bool) {
    let size = sizes[id];
    if big {
        s390x_u32(size >> 32);
        s390x_u32(size);
    } else {
        emit64(size);
    }
    append_spelling(id);
}

fn append_spelling(id: i64) {
    let size = sizes[id];
    if offset + size > len(image) {
        make_room(size);
    }
    offset = copy_spelling(image, offset, id);
}

fn patch32(at: i64, value: i64) {
    image[at] = value;
    image[at + 1] = value >> 8;
    image[at + 2] = value >> 16;
    image[at + 3] = value >> 24;
}

fn emit32(value: i64) {
    if offset + 4 > len(image) {
        image = expand(image);
    }
    patch32(offset, value);
    offset = offset + 4;
}

fn emit64(value: i64) {
    emit32(value);
    emit32(value >> 32);
}

fn emit_uleb(value: i64) {
    var x = value;
    while x >= 128 {
        byte(x | 128);
        x = x >> 7;
    }
    byte(x);
}

fn emit_sleb(value: i64) {
    var x = value;
    while x < -64 || x > 63 {
        byte(x | 128);
        x = x >> 7;
    }
    byte(x & 127);
}
