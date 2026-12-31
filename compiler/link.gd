// The seed supplies linked runtime bytes and inter-section rel32 references.
// Recovering the target from the linked displacement also covers local labels.
fn read16(s: str, i: i64) -> i64 {
    return s[i] | (s[i + 1] << 8);
}

fn link_runtime() {
    let count = len(RT_PARTS) / 2 - 1;
    let owners = vec(len(RT_IMAGE));
    let live = buf(count);
    var part = 0;
    var i = 0;
    while part < count {
        let end = read16(RT_PARTS, (part + 1) * 2);
        while i < end {
            owners[i] = part;
            if fixups[runtime_base + i] != 0 {
                live[part] = 1;
            }
            i = i + 1;
        }
        part = part + 1;
    }

    var changed = true;
    while changed {
        changed = false;
        i = 0;
        while i < len(RT_EDGES) {
            let src = owners[read16(RT_EDGES, i)];
            let dst = owners[read16(RT_EDGES, i + 2)];
            if live[src] == 1 && live[dst] == 0 {
                live[dst] = 1;
                changed = true;
            }
            i = i + 4;
        }
    }

    let delta = vec(count);
    part = 0;
    while part < count {
        if live[part] == 1 {
            i = read16(RT_PARTS, part * 2);
            let end = read16(RT_PARTS, part * 2 + 2);
            // Keep the byte-sum loop inside a 32-byte block and the VNNI
            // pair loop at a stable cache-line offset across callers.
            if i == RT_BYTE_SUM || i == RT_BATCH32 {
                let mask = if i == RT_BATCH32 { 63 } else { 31 };
                while (offset & mask) != 0 {
                    byte(0x90);
                }
            }
            delta[part] = offset - i;
            while i < end {
                resolve(fixups[runtime_base + i], offset);
                byte(RT_IMAGE[i]);
                i = i + 1;
            }
        }
        part = part + 1;
    }
    i = 0;
    while i < len(RT_EDGES) {
        let src = read16(RT_EDGES, i);
        if live[owners[src]] != 0 {
            let dst = read16(RT_EDGES, i + 2);
            let at = src + delta[owners[src]];
            patch32(at, dst + delta[owners[dst]] - at - 4);
        }
        i = i + 4;
    }
}
