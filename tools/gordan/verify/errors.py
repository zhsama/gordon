"""Diagnostics for proof obligations and unsupported compiler IR."""


class VerificationError(Exception):
    pass


def location(fn, node):
    return f"{fn['file']}:{node['line']}:{node['column']}"


def fail(fn, node, reason):
    raise VerificationError(f"{location(fn, node)}: error: {fn['name']}: {reason}")
