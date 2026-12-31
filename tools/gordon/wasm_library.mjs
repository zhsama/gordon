const arrays = new Map([
    ["str", Uint8Array],
    ["buf", Uint8Array],
    ["vec32", Uint32Array],
    ["vec", BigInt64Array],
    ["vecf", Float64Array],
]);
const scalars = new Set(["i64", "u64", "bool", "f64"]);
const encoder = new TextEncoder();
const littleEndian = new Uint8Array(new Uint16Array([1]).buffer)[0] === 1;

// Read the actual typed array brand and size, even across realms or for subclasses
// with custom getters. Never pass a Wasm view to a caller's overridden set().
const typedArray = Object.getPrototypeOf(Uint8Array.prototype);
const arrayName = Object.getOwnPropertyDescriptor(typedArray, Symbol.toStringTag).get;
const arrayLength = Object.getOwnPropertyDescriptor(typedArray, "length").get;

function readInterface(module, wasm) {
    const sections = WebAssembly.Module.customSections(module, "gordon.interface");
    if (sections.length !== 1) throw new TypeError("expected one gordon.interface section");
    const manifest = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(sections[0]));
    if (manifest?.version !== 1) throw new TypeError("unsupported gordon.interface version");
    if (!Array.isArray(manifest.functions) || !(wasm.memory instanceof WebAssembly.Memory) ||
        typeof wasm.gd_array !== "function" || typeof wasm.gd_reset !== "function" ||
        typeof wasm.gd_error !== "function") {
        throw new TypeError("invalid Gordon library");
    }
    return manifest.functions;
}

function checkSignature(fn, wasm) {
    if (typeof fn.name !== "string" || typeof fn.symbol !== "string" ||
        typeof fn.packed !== "boolean" || typeof fn.staticRequires !== "boolean" ||
        !Array.isArray(fn.parameters) || !(scalars.has(fn.result) || fn.result === "void") ||
        typeof wasm[fn.symbol] !== "function" ||
        wasm[fn.symbol].length !== (fn.packed ? 1 : fn.parameters.length)) {
        throw new TypeError("invalid Gordon function signature");
    }
    for (const { name, type, mutable } of fn.parameters) {
        if (typeof name !== "string" || typeof mutable !== "boolean" ||
            (!arrays.has(type) && !scalars.has(type)) ||
            (mutable && (type === "str" || !arrays.has(type)))) {
            throw new TypeError(`invalid parameter in ${fn.name}`);
        }
    }
}

function argument({ name, type }, value, bits) {
    if ((type === "i64" || type === "u64") && typeof value === "bigint") {
        const word = type === "u64" ? BigInt.asUintN(64, value) : BigInt.asIntN(64, value);
        if (word !== value) throw new RangeError(`${name} is outside ${type} range`);
        return value;
    }
    if (type === "bool" && typeof value === "boolean") return BigInt(value);
    if (type === "f64" && typeof value === "number") {
        bits.setFloat64(0, value);
        return bits.getBigInt64(0);
    }
    if (type === "str" && typeof value === "string") return encoder.encode(value);
    const Type = arrays.get(type);
    if (Type && arrayName.call(value) === Type.name) return value;
    throw new TypeError(`expected ${type} for ${name}`);
}

// Swap only the Wasm copy. Same-type bulk copies preserve NaN payloads and -0.
function swapIfNeeded(view) {
    const width = view.BYTES_PER_ELEMENT;
    if (littleEndian || width === 1) return;
    const bytes = new Uint8Array(view.buffer, view.byteOffset, view.byteLength);
    for (let i = 0; i < bytes.length; i += width) bytes.subarray(i, i + width).reverse();
}

function store(wasm, Type, value, length) {
    const address = wasm.gd_array(BigInt(length), BigInt(Type.BYTES_PER_ELEMENT));
    const data = new Type(wasm.memory.buffer, Number(address) + 8, length);
    data.set(value);
    swapIfNeeded(data);
    return address;
}

function invoke(wasm, fn, values, bits) {
    const writes = [];
    const words = values.map((value, i) => {
        if (typeof value === "bigint") return value;
        const { type, mutable } = fn.parameters[i];
        const Type = arrays.get(type);
        const length = arrayLength.call(value);
        const address = store(wasm, Type, value, length);
        if (mutable) writes.push({ Type, value, address, length });
        return address;
    });
    const result = fn.packed
        ? wasm[fn.symbol](store(wasm, BigInt64Array, words, words.length))
        : wasm[fn.symbol](...words);
    // Later arguments and the callee can grow memory and detach earlier views.
    for (const { Type, value, address, length } of writes) {
        const data = new Type(wasm.memory.buffer, Number(address) + 8, length);
        swapIfNeeded(data);
        typedArray.set.call(value, data);
    }
    wasm.gd_reset(0n);
    if (fn.result === "i64") return result;
    if (fn.result === "u64") return BigInt.asUintN(64, result);
    if (fn.result === "bool") return result !== 0n;
    if (fn.result === "f64") {
        bits.setBigInt64(0, result);
        return bits.getFloat64(0);
    }
}

export async function instantiate(input) {
    // Node 24 accepts typed array sources but rejects DataView directly.
    if (ArrayBuffer.isView(input) && !arrayName.call(input)) {
        const get = key => Object.getOwnPropertyDescriptor(DataView.prototype, key).get.call(input);
        input = new Uint8Array(get("buffer"), get("byteOffset"), get("byteLength"));
    }
    const loaded = await WebAssembly.instantiate(input);
    const module = loaded.module ?? input;
    let available = (loaded.instance ?? loaded).exports;
    const functions = Object.create(null);
    const bits = new DataView(new ArrayBuffer(8));
    for (const fn of readInterface(module, available)) {
        checkSignature(fn, available);
        if (fn.name in functions) throw new TypeError(`duplicate Gordon function ${fn.name}`);
        functions[fn.name] = (...args) => {
            if (args.length !== fn.parameters.length) {
                throw new TypeError(`${fn.name} expects ${fn.parameters.length} arguments`);
            }
            const values = fn.parameters.map((p, i) => argument(p, args[i], bits));
            // Only a clean instance can be reused. A trap may leave the arena
            // and the runtime's linear stack in the middle of an operation.
            const wasm = available ?? new WebAssembly.Instance(module).exports;
            available = null;
            try {
                const result = invoke(wasm, fn, values, bits);
                available = wasm;
                return result;
            } catch (error) {
                const address = Number(wasm.gd_error());
                if (!address) throw error;
                const bytes = new Uint8Array(wasm.memory.buffer, address);
                const message = new TextDecoder().decode(bytes.subarray(0, bytes.indexOf(0)));
                throw new WebAssembly.RuntimeError(message, { cause: error });
            }
        };
    }
    return { functions };
}
