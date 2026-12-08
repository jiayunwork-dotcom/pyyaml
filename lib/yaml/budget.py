"""Expanded-node budget for the safe load/dump entry points.

The receiver of an untrusted YAML document often wants a hard cap on how
many nodes the document expands to *along references* before any Python
object is constructed.  This module implements the shared counting used by

* ``yaml.safe_load(stream, max_expanded_nodes=N)``
* ``yaml.safe_load_all(stream, max_expanded_nodes=N)``
* ``yaml.SafeLoader(stream, max_expanded_nodes=N)``
* ``yaml.safe_dump(data, stream=out, max_expanded_nodes=N)``

Counting rules (per document, applied to the composed node graph):

* every scalar, sequence and mapping counts as one node, including the
  root; mapping keys and values both count;
* an alias counts as the pointed-to subtree expanded again at that
  location (shared nodes are counted once per reference);
* a ``<<`` merge key makes the *receiving* mapping count all keys and
  values of every source after recursive merging -- overridden entries
  count too.  The merge key itself, the merge sequence and the source
  mappings' own node are *not* charged at the merge position, while the
  source mappings count normally everywhere else they appear;
* a plain string key ``"<<"`` (tag ``tag:yaml.org,2002:str``) counts as an
  ordinary key;
* exactly ``N`` nodes pass; exceeding the budget or expanding a cycle
  (alias or merge) raises :class:`yaml.YAMLError`.

``max_expanded_nodes=None`` (or omitting the argument) keeps the legacy
unlimited behavior.  Any other value must be a positive integer --
booleans are rejected even though ``bool`` subclasses ``int`` -- and
invalid values raise :class:`ValueError`.
"""

from .error import YAMLError
from .nodes import ScalarNode, SequenceNode, MappingNode

__all__ = [
    "validate_budget",
    "check_expanded_budget",
    "count_expanded_nodes",
]

MERGE_TAG = "tag:yaml.org,2002:merge"


def validate_budget(value):
    """Normalize the ``max_expanded_nodes`` parameter.

    Returns ``None`` for ``None`` (budget disabled, legacy behavior) and
    the integer itself for a valid budget.  Raises :class:`ValueError`
    for anything else: booleans, non-integers, zero and negatives.
    """
    if value is None:
        return None
    # bool is a subclass of int -- reject it explicitly first.
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(
            "max_expanded_nodes must be a positive integer or None, "
            "got %r" % (value,)
        )
    if value <= 0:
        raise ValueError(
            "max_expanded_nodes must be a positive integer, got %d" % value
        )
    return value


def count_expanded_nodes(root):
    """Count the expanded nodes of a composed document (no budget limit).

    Still raises :class:`yaml.YAMLError` when the expansion contains a
    cycle, because such a document has no finite expanded size.
    """
    return _expand(root, None)


def check_expanded_budget(root, budget):
    """Enforce the expanded-node ``budget`` on a composed document.

    Returns the expanded node count (which is ``<= budget``).  Raises
    :class:`yaml.YAMLError` when the expansion exceeds ``budget`` or
    contains an expansion cycle.  The count short-circuits as soon as the
    budget is exceeded, so rejected documents are refused cheaply.
    """
    return _expand(root, budget)


def _expand(root, limit):
    counter = 0
    # id() of the container nodes on the current expansion path.  Aliases
    # legitimately revisit shared nodes *siblings*-wise (that is the whole
    # point of expansion counting), but meeting a node that is still being
    # expanded means the expansion would never terminate.
    stack = set()

    def charge():
        nonlocal counter
        counter += 1
        if limit is not None and counter > limit:
            raise YAMLError(
                "expanded node budget of %d exceeded" % limit
            )

    def enter(node):
        marker = id(node)
        if marker in stack:
            raise YAMLError(
                "expansion cycle detected: a node expands to itself "
                "through aliases or '<<' merges"
            )
        stack.add(marker)
        return marker

    def count_node(node):
        if isinstance(node, ScalarNode):
            charge()
            return
        if isinstance(node, SequenceNode):
            marker = enter(node)
            try:
                charge()
                for item in node.value:
                    count_node(item)
            finally:
                stack.discard(marker)
            return
        if isinstance(node, MappingNode):
            charge()
            count_pairs(node)
            return
        raise YAMLError(
            "cannot count expanded nodes: unsupported node type %r"
            % type(node).__name__
        )

    def count_pairs(mapping):
        # The mapping's own node is charged by the caller; here only its
        # entries are.  Merge sources are expanded through this same
        # function, which also detects merge/alias expansion cycles.
        marker = enter(mapping)
        try:
            for key, value in mapping.value:
                if isinstance(key, ScalarNode) and key.tag == MERGE_TAG:
                    count_merge_value(value)
                else:
                    count_node(key)
                    count_node(value)
        finally:
            stack.discard(marker)

    def count_merge_value(value):
        # At a merge position neither the '<<' key itself, nor the merge
        # sequence, nor the source mappings' own node are charged; only
        # the (recursively merged) keys and values of every source are.
        # A non-mapping merge value is invalid YAML for SafeLoader; it is
        # charged as an ordinary subtree here and construction rejects it
        # afterwards with a regular YAMLError.
        if isinstance(value, MappingNode):
            count_pairs(value)
        elif isinstance(value, SequenceNode):
            for item in value.value:
                if isinstance(item, MappingNode):
                    count_pairs(item)
                else:
                    count_node(item)
        else:
            count_node(value)

    count_node(root)
    return counter
