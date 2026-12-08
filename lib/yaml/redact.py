"""Redaction extension for :func:`yaml.safe_dump` and :func:`yaml.safe_load`.

This module implements the ``redact_paths`` / ``require_redacted`` options
added to the two safe entry points:

* ``yaml.safe_dump(source, redact_paths=paths)`` parses a single YAML
  document given as text, resolves every path to the mapping entry that
  actually declares the selected scalar (following ``<<`` merge precedence
  and container/value aliasing), replaces that *declaration slot* with the
  string ``[REDACTED]`` and serializes the resulting node graph while keeping
  every ``<<`` receiver/source/order and every container alias/cycle.
* ``yaml.safe_load(stream, require_redacted=paths)`` validates the same
  document rules and checks that every resolved declaration currently holds
  the string ``[REDACTED]``; only then does it return the ordinary
  ``SafeLoader`` result.

The path contract (see :func:`validate_paths`) is shared by both entry
points.  Malformed ``paths`` raise :class:`ValueError`; malformed or
out-of-contract YAML documents raise :class:`yaml.YAMLError`.

Both entry points also accept ``max_expanded_nodes=N`` (see
:mod:`yaml.budget`): the dump side counts the *redacted* YAML it would
emit, the load side counts the received document, and in both cases the
budget check must pass in addition to every redaction rule.
"""

from __future__ import annotations

import io

from .error import YAMLError
from .nodes import MappingNode, ScalarNode, SequenceNode
from .loader import SafeLoader
from .dumper import SafeDumper
from .budget import check_expanded_budget, validate_budget

try:  # Stock PyYAML represents aliases as AliasNode; the bundled tree resolves
    # aliases to shared node objects during composition and has no such class.
    from .nodes import AliasNode
except ImportError:  # pragma: no cover
    AliasNode = None

__all__ = [
    "REDACTED_VALUE",
    "validate_paths",
    "redact_dump",
    "verify_redacted_load",
]

#: The exact replacement string and the only accepted verification value.
REDACTED_VALUE = "[REDACTED]"

MERGE_TAG = "tag:yaml.org,2002:merge"
VALUE_TAG = "tag:yaml.org,2002:value"
STR_TAG = "tag:yaml.org,2002:str"
MAP_TAG = "tag:yaml.org,2002:map"
SEQ_TAG = "tag:yaml.org,2002:seq"

SCALAR_ALLOWED_TAGS = frozenset(
    {
        "tag:yaml.org,2002:null",
        "tag:yaml.org,2002:bool",
        "tag:yaml.org,2002:int",
        "tag:yaml.org,2002:float",
        STR_TAG,
    }
)


# ---------------------------------------------------------------------------
# Path parameter validation
# ---------------------------------------------------------------------------

def validate_paths(paths):
    """Validate the ``paths`` parameter shape.

    ``paths`` must be a non-empty tuple of non-empty tuples.  Inside a path,
    strings select mapping keys and non-negative integers select list
    elements; booleans are rejected (they are ints in Python) and every other
    element type is rejected.  Returns the normalized tuple of paths.

    Raises :class:`ValueError` for any contract violation.
    """
    if not isinstance(paths, tuple) or len(paths) == 0:
        raise ValueError(
            "redact_paths/require_redacted must be a non-empty tuple of "
            "non-empty tuples"
        )
    normalized = []
    for path in paths:
        if not isinstance(path, tuple) or len(path) == 0:
            raise ValueError("every redaction path must be a non-empty tuple")
        for element in path:
            # bool is a subclass of int -- check it first.
            if isinstance(element, bool):
                raise ValueError("boolean path elements are not allowed")
            if isinstance(element, str):
                continue
            if isinstance(element, int):
                if element < 0:
                    raise ValueError(
                        "integer path elements must be non-negative"
                    )
                continue
            raise ValueError(
                "path elements must be strings (mapping keys) or "
                "non-negative integers (list indices)"
            )
        normalized.append(path)
    return tuple(normalized)


# ---------------------------------------------------------------------------
# Input handling / single-document composition
# ---------------------------------------------------------------------------

def _coerce_raw(stream):
    """Accept ``str``/``bytes`` or a text/binary stream and return raw input.

    Strings and bytes are passed through (the YAML reader handles encoding);
    file-like objects are read fully so callers can validate before writing
    anything to an output stream.
    """
    if isinstance(stream, str):
        return stream
    if isinstance(stream, (bytes, bytearray)):
        return bytes(stream)
    read = getattr(stream, "read", None)
    if callable(read):
        data = read()
        if isinstance(data, bytearray):
            return bytes(data)
        return data
    raise TypeError(
        "expected a YAML string, bytes, or a readable text stream, "
        "got %r" % type(stream).__name__
    )


def compose_single_document(raw):
    """Compose exactly one YAML document into a node graph.

    Raises :class:`yaml.YAMLError` (scanner/parser/composer errors or a
    document count other than one).
    """
    loader = SafeLoader(raw)
    try:
        roots = []
        while loader.check_node():
            roots.append(loader.get_node())
    finally:
        loader.dispose()
    if len(roots) != 1:
        raise YAMLError(
            "the redaction extension processes exactly one YAML document; "
            "found %d document(s)" % len(roots)
        )
    return roots[0]


# ---------------------------------------------------------------------------
# Document validation
# ---------------------------------------------------------------------------

def _collect_merge_sources(value, visited, edges):
    """Validate a ``<<`` value and return its ordered list of source maps."""
    if isinstance(value, MappingNode):
        _validate_node(value, visited, edges)
        return [value]
    if isinstance(value, SequenceNode):
        _validate_node(value, visited, edges)
        sources = []
        for item in value.value:
            if not isinstance(item, MappingNode):
                raise YAMLError(
                    "a merge source must be a mapping or a sequence of "
                    "mappings; found %s" % type(item).__name__
                )
            sources.append(item)
        return sources
    raise YAMLError(
        "a merge key ('<<') value must be a mapping or a sequence of "
        "mappings; found %s" % type(value).__name__
    )


def _validate_node(node, visited, edges):
    """Validate the allowed node grammar, cycle-safely.

    ``visited`` maps ``id(node)`` for graph nodes already checked (container
    graphs may share nodes and contain cycles through aliases).  ``edges``
    collects merge-relationship edges ``mapping -> [source mappings]`` for
    the acyclicity check.
    """
    if node is None:
        # A null *document* is handled by the caller; a null scalar is a
        # ScalarNode with the null tag, never Python None inside the graph.
        raise YAMLError("invalid YAML node: None")
    marker = id(node)
    if marker in visited:
        return
    visited.add(marker)

    if isinstance(node, ScalarNode):
        if node.tag not in SCALAR_ALLOWED_TAGS:
            raise YAMLError(
                "unsupported scalar tag %r; only strings, integers, floats, "
                "booleans and null are allowed" % (node.tag,)
            )
        return

    if isinstance(node, SequenceNode):
        if node.tag != SEQ_TAG:
            raise YAMLError(
                "unsupported sequence tag %r" % (node.tag,)
            )
        for item in node.value:
            _validate_node(item, visited, edges)
        return

    if isinstance(node, MappingNode):
        if node.tag != MAP_TAG:
            raise YAMLError(
                "unsupported mapping tag %r" % (node.tag,)
            )
        seen_plain_keys = {}
        merge_sources = None
        merge_count = 0
        for pair in node.value:
            key, value = pair
            if isinstance(key, ScalarNode) and key.tag == MERGE_TAG:
                merge_count += 1
                if merge_count > 1:
                    raise YAMLError(
                        "a mapping may contain at most one '<<' merge key"
                    )
                merge_sources = _collect_merge_sources(value, visited, edges)
                continue
            if not isinstance(key, ScalarNode) or key.tag not in (
                STR_TAG,
                VALUE_TAG,
            ):
                raise YAMLError(
                    "mapping keys must be strings; found key tag %r"
                    % (getattr(key, "tag", None),)
                )
            key_text = key.value
            if key_text in seen_plain_keys:
                raise YAMLError(
                    "duplicate ordinary mapping key %r" % key_text
                )
            seen_plain_keys[key_text] = True
            _validate_node(value, visited, edges)
        if merge_sources is not None:
            edges[node] = merge_sources
        return

    if AliasNode is not None and isinstance(node, AliasNode):  # pragma: no cover
        raise YAMLError("unresolved YAML alias %r" % getattr(node, "anchor", None))

    raise YAMLError("unsupported YAML node type %r" % type(node).__name__)


def _check_merge_cycles(edges):
    """Reject cycles formed solely by ``<<`` merge relationships."""
    color = {}  # id(mapping) -> 0 (unseen), 1 (on stack), 2 (done)

    def visit(mapping):
        color[id(mapping)] = 1
        for source in edges.get(mapping, ()):  # ordered sources
            source_id = id(source)
            state = color.get(source_id, 0)
            if state == 1:
                raise YAMLError(
                    "merge relationship cycle detected through '<<'"
                )
            if state == 0:
                visit(source)
        color[id(mapping)] = 2

    for mapping in edges:
        if color.get(id(mapping), 0) == 0:
            visit(mapping)


def validate_document(root):
    """Run all document-level constraints and merge-cycle detection."""
    if root is None:
        raise YAMLError(
            "the redaction extension requires a non-empty YAML document"
        )
    visited = set()
    merge_edges = {}
    _validate_node(root, visited, merge_edges)
    _check_merge_cycles(merge_edges)


# ---------------------------------------------------------------------------
# Merge-aware path resolution to the declaring entry
# ---------------------------------------------------------------------------

def _is_merge_key(key):
    return isinstance(key, ScalarNode) and key.tag == MERGE_TAG


def _merge_source_maps(value):
    """Return the ordered source mappings of a validated merge value."""
    if isinstance(value, MappingNode):
        return [value]
    return [item for item in value.value if isinstance(item, MappingNode)]


def lookup_declaration(mapping, key):
    """Find the winning declaration of ``key`` inside ``mapping``.

    Precedence (matching the specification):

    1. an explicit ordinary key of the receiver mapping wins;
    2. otherwise merge sources are tried in their listed order;
    3. a source's own explicit keys beat its inherited merges.

    Returns ``(owner_mapping, stored_pair)`` where ``stored_pair`` is the
    exact ``(key_node, value_node)`` tuple living in ``owner_mapping.value``
    (the actual declaring entry), or ``None`` when the key is not declared.
    """
    # Explicit entries of this receiver (every ordinary pair).
    for pair in mapping.value:
        key_node = pair[0]
        if _is_merge_key(key_node):
            continue
        if (
            isinstance(key_node, ScalarNode)
            and key_node.tag in (STR_TAG, VALUE_TAG)
            and key_node.value == key
        ):
            return mapping, pair

    # Merge sources, in order; at most one merge key per mapping.
    for pair in mapping.value:
        if _is_merge_key(pair[0]):
            for source in _merge_source_maps(pair[1]):
                found = lookup_declaration(source, key)
                if found is not None:
                    return found
            break
    return None


def resolve_path(root, path):
    """Resolve a validated path to its declaring mapping pair.

    Returns ``(owner_mapping, stored_pair)`` -- the mapping that actually
    declares the winning key entry and that entry's stored pair.  Raises
    :class:`ValueError` when navigation fails: a string key hits a
    non-mapping, an integer index hits a non-sequence, an index is out of
    range, a key is missing, or the path does not end with a string mapping
    key.
    """
    node = root
    for index, element in enumerate(path):
        last = index == len(path) - 1
        if isinstance(element, str):
            if not isinstance(node, MappingNode):
                raise ValueError(
                    "path element %r selects a mapping key, but the current "
                    "node is %s" % (element, type(node).__name__)
                )
            found = lookup_declaration(node, element)
            if found is None:
                raise ValueError(
                    "mapping key %r is not declared along path %r"
                    % (element, path)
                )
            if last:
                return found
            # Continue navigating through the winning declared value.
            node = found[1][1]
        else:  # non-negative int (booleans rejected during validation)
            if last:
                raise ValueError(
                    "path %r must end with a mapping key (string), not a "
                    "list index" % (path,)
                )
            if not isinstance(node, SequenceNode):
                raise ValueError(
                    "path index %d selects a list element, but the current "
                    "node is %s" % (element, type(node).__name__)
                )
            if element >= len(node.value):
                raise ValueError(
                    "list index %d is out of range (length %d) along path %r"
                    % (element, len(node.value), path)
                )
            node = node.value[element]
    raise ValueError("empty path %r" % (path,))  # pragma: no cover


# ---------------------------------------------------------------------------
# Redaction transform + serialization
# ---------------------------------------------------------------------------

def _new_redacted_scalar():
    # Explicit single-quote style guarantees the marker is emitted as the
    # string '[REDACTED]' even though it begins with a flow indicator '['.
    return ScalarNode(STR_TAG, REDACTED_VALUE, None, None, style="'")


def _apply_redactions(targets):
    """Replace each targeted declaration slot with a fresh marker scalar.

    Only the specific pair's value reference is replaced.  An anchored scalar
    shared through aliases by *other* declarations keeps its original node
    and value, exactly as required.
    """
    for owner, pair in targets:
        for slot_index, candidate in enumerate(owner.value):
            if candidate is pair:  # identity: the exact stored pair
                owner.value[slot_index] = (pair[0], _new_redacted_scalar())
                break
        else:  # pragma: no cover - resolution guarantees the pair lives here
            raise YAMLError("internal error: declaration pair not found")


def _serialize_node(root):
    # Use PyYAML's own serializer on the node graph: it preserves tags,
    # quoting, the '<<' pairs/order, and emits identity anchors/aliases for
    # shared containers and cycles (anchor names are free to change).
    buffer = io.StringIO()
    from . import serialize as yaml_serialize

    yaml_serialize(root, stream=buffer, Dumper=SafeDumper)
    return buffer.getvalue()


def redact_dump(source, paths, stream=None, max_expanded_nodes=None):
    """Redact ``source`` (a YAML string) at ``paths``.

    With ``stream is None`` returns the redacted YAML string.  With a text
    ``stream`` writes the result to it and returns ``None``.  Nothing is
    written to ``stream`` unless parsing, validation, path resolution and
    serialization all succeed.

    When ``max_expanded_nodes`` is a positive integer, the *redacted*
    document -- exactly the YAML that would be emitted -- must fit the
    expanded-node budget; over-budget output or an expansion cycle raises
    :class:`yaml.YAMLError` before anything is written.  Invalid budgets
    raise :class:`ValueError`.
    """
    paths = validate_paths(paths)
    budget = validate_budget(max_expanded_nodes)
    raw = _coerce_raw(source)
    root = compose_single_document(raw)
    validate_document(root)

    targets = []
    unique_pairs = set()
    for path in paths:
        owner, pair = resolve_path(root, path)
        value = pair[1]
        if not (
            isinstance(value, ScalarNode)
            and value.tag in SCALAR_ALLOWED_TAGS
        ):
            raise ValueError(
                "path %r must end at a mapping key selecting an existing "
                "scalar value" % (path,)
            )
        pair_id = id(pair)
        if pair_id not in unique_pairs:
            unique_pairs.add(pair_id)
            targets.append((owner, pair))

    _apply_redactions(targets)
    if budget is not None:
        # The budget applies to the redacted document: the exact YAML the
        # receiver will expand when reading it back.
        check_expanded_budget(root, budget)
    output = _serialize_node(root)

    if stream is not None:
        stream.write(output)
        return None
    return output


# ---------------------------------------------------------------------------
# Recipient-side verification
# ---------------------------------------------------------------------------

def verify_redacted_load(stream, paths, max_expanded_nodes=None):
    """Verify ``stream`` against ``paths`` and return safe-loaded data.

    Every resolved declaration must currently be the exact string
    ``[REDACTED]``; otherwise :class:`yaml.YAMLError` is raised.  Path
    parameter/navigation defects raise :class:`ValueError` per the shared
    path contract.  On success the document is constructed with the ordinary
    :class:`SafeLoader` (merge expansion and all).

    When ``max_expanded_nodes`` is a positive integer, the document must
    additionally fit the expanded-node budget -- both checks must pass
    before any data is returned.  Invalid budgets raise :class:`ValueError`.
    """
    paths = validate_paths(paths)
    budget = validate_budget(max_expanded_nodes)
    raw = _coerce_raw(stream)
    root = compose_single_document(raw)
    validate_document(root)
    if budget is not None:
        check_expanded_budget(root, budget)

    for path in paths:
        _owner, pair = resolve_path(root, path)
        value = pair[1]
        if not (
            isinstance(value, ScalarNode)
            and value.tag == STR_TAG
            and value.value == REDACTED_VALUE
        ):
            raise YAMLError(
                "redaction verification failed for path %r: the resolved "
                "declaration is not the string %r" % (path, REDACTED_VALUE)
            )

    loader = SafeLoader(raw)
    try:
        return loader.get_single_data()
    finally:
        loader.dispose()
