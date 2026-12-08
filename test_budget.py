#!/usr/bin/env python3
"""Tests for the ``max_expanded_nodes`` expanded-node budget shared by the
safe read/write entry points:

* ``yaml.safe_load(stream, max_expanded_nodes=N)``
* ``yaml.safe_load_all(stream, max_expanded_nodes=N)``
* ``yaml.SafeLoader(stream, max_expanded_nodes=N)`` (``get_single_data()``
  and ``get_data()`` both enforce it)
* ``yaml.safe_dump(data, stream=out, max_expanded_nodes=N)``

Counting rules (per document): scalars, sequences and mappings each count
as one node, the root counts, mapping keys and values both count; aliases
re-expand the pointed-to subtree at each reference; a ``<<`` merge key
makes the receiver count the recursively merged keys/values of every
source (overridden ones too) while the merge key itself, the merge
sequence and the source mappings' own nodes are not charged at the merge
position; a plain string key ``"<<"`` counts as an ordinary key; exactly
``N`` nodes pass.  Over-budget documents and expansion cycles raise
``yaml.YAMLError``; invalid budgets raise ``ValueError``.

Runs with the standard library only (unittest):

    python3 /workspace/test_budget.py

It is also collectable by pytest.  The bundled PyYAML source lives in
/workspace/lib and is inserted on sys.path before importing yaml.
"""

import io
import os
import sys
import unittest

WORKSPACE = os.path.dirname(os.path.abspath(__file__))
LIB = os.path.join(WORKSPACE, "lib")
for _p in (LIB, WORKSPACE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import yaml  # noqa: E402

DATA_DIR = os.path.join(WORKSPACE, "tests", "legacy_tests", "data")
DEMO_DIR = os.path.join(WORKSPACE, "demo")


def compose(text):
    return yaml.compose(text, Loader=yaml.SafeLoader)


def expanded_count(text):
    """Expanded node count of the first document in ``text``."""
    return yaml.count_expanded_nodes(compose(text))


def fixture(name):
    with open(os.path.join(DATA_DIR, name), encoding="utf-8") as handle:
        return handle.read()


class RecordingStream(io.StringIO):
    """A text stream that counts how often write() was called."""

    def __init__(self):
        super().__init__()
        self.write_calls = 0

    def write(self, text):
        self.write_calls += 1
        return super().write(text)


class ForwardOnlyStream:
    """A read()-only character stream: no seek/tell, chunks arrive in
    order and are consumed exactly once (socket-style input)."""

    def __init__(self, chunks):
        self._chunks = iter(chunks)
        self._pending = ""
        self._eof = False

    def read(self, size=-1):
        while not self._eof and (size is None or size < 0
                                 or len(self._pending) < size):
            chunk = next(self._chunks, None)
            if chunk is None:
                self._eof = True
            else:
                self._pending += chunk
        if size is None or size < 0:
            size = len(self._pending)
        head, self._pending = self._pending[:size], self._pending[size:]
        return head


# ---------------------------------------------------------------------------
# 1. Budget parameter contract -> ValueError (None keeps legacy behavior)
# ---------------------------------------------------------------------------

BAD_BUDGETS = [0, -1, -100, True, False, 1.5, 0.0, "3", (4,), object()]

REDACT_SRC = "a: secret\n"
REDACT_PATHS = (("a",),)
REDACTED_DOC = yaml.safe_dump(REDACT_SRC, redact_paths=REDACT_PATHS)


class TestBudgetParameterValidation(unittest.TestCase):
    def test_none_keeps_legacy_behavior(self):
        self.assertEqual(yaml.safe_load("a: 1\n"), {"a": 1})
        self.assertEqual(
            yaml.safe_load("a: 1\n", max_expanded_nodes=None), {"a": 1}
        )
        self.assertEqual(
            list(yaml.safe_load_all("a: 1\n", max_expanded_nodes=None)),
            [{"a": 1}],
        )
        self.assertEqual(
            yaml.safe_dump({"a": 1}, max_expanded_nodes=None), "a: 1\n"
        )
        loader = yaml.SafeLoader("a: 1\n", max_expanded_nodes=None)
        try:
            self.assertEqual(loader.get_single_data(), {"a": 1})
        finally:
            loader.dispose()

    def test_positive_integer_accepted(self):
        self.assertEqual(
            yaml.safe_load("a: 1\n", max_expanded_nodes=3), {"a": 1}
        )
        self.assertEqual(
            yaml.safe_dump({"a": 1}, max_expanded_nodes=3), "a: 1\n"
        )

    def test_bad_budgets_safe_load(self):
        for bad in BAD_BUDGETS:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    yaml.safe_load("a: 1\n", max_expanded_nodes=bad)

    def test_bad_budgets_safe_load_all_raise_immediately(self):
        # safe_load_all returns a generator, but the ValueError must be
        # raised at call time, before any iteration.
        for bad in BAD_BUDGETS:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    yaml.safe_load_all("a: 1\n", max_expanded_nodes=bad)

    def test_bad_budgets_safe_dump(self):
        for bad in BAD_BUDGETS:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    yaml.safe_dump({"a": 1}, max_expanded_nodes=bad)

    def test_bad_budgets_safe_loader_constructor(self):
        for bad in BAD_BUDGETS:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    yaml.SafeLoader("a: 1\n", max_expanded_nodes=bad)

    def test_bad_budgets_with_redaction_options(self):
        for bad in BAD_BUDGETS:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    yaml.safe_dump(
                        REDACT_SRC,
                        redact_paths=REDACT_PATHS,
                        max_expanded_nodes=bad,
                    )
                with self.assertRaises(ValueError):
                    yaml.safe_load(
                        REDACTED_DOC,
                        require_redacted=REDACT_PATHS,
                        max_expanded_nodes=bad,
                    )


# ---------------------------------------------------------------------------
# 2. Counting semantics: nodes, root, keys+values, exact-N passes
# ---------------------------------------------------------------------------

class TestCountingSemantics(unittest.TestCase):
    # (document, expanded node count)
    CASES = [
        ("hello\n", 1),                      # a single scalar (the root)
        ("- 1\n- 2\n", 3),                   # sequence + two scalars
        ("a: 1\n", 3),                       # mapping + key + value
        ("a: {b: [1, 2]}\n", 7),             # nesting charges every level
        ("a: &s [1, 2]\nb: *s\n", 9),        # alias re-expands the subtree
        ("a: &s secret\nb: *s\n", 5),        # scalar alias counts again
        ("x: &x {k: 1}\na: *x\nb: *x\n", 13),
    ]

    def test_counts_match_helper(self):
        for text, expected in self.CASES:
            with self.subTest(text=text):
                self.assertEqual(expanded_count(text), expected)

    def test_exact_budget_passes_one_less_fails(self):
        for text, count in self.CASES:
            with self.subTest(text=text):
                self.assertEqual(
                    yaml.safe_load(text, max_expanded_nodes=count),
                    yaml.safe_load(text),
                )
                if count > 1:
                    with self.assertRaises(yaml.YAMLError):
                        yaml.safe_load(text, max_expanded_nodes=count - 1)

    def test_budget_error_is_yamlerror_not_valueerror(self):
        with self.assertRaises(yaml.YAMLError):
            yaml.safe_load("a: [1, 2, 3]\n", max_expanded_nodes=2)
        self.assertFalse(issubclass(yaml.YAMLError, ValueError))

    def test_empty_document_and_stream(self):
        self.assertIsNone(yaml.safe_load("", max_expanded_nodes=1))
        self.assertEqual(list(yaml.safe_load_all("", max_expanded_nodes=1)), [])


# ---------------------------------------------------------------------------
# 3. Aliases: expansion counting, identity preserved after a pass
# ---------------------------------------------------------------------------

class TestAliasExpansion(unittest.TestCase):
    def test_alias_identity_preserved(self):
        data = yaml.safe_load("a: &x [1, 2]\nb: *x\n", max_expanded_nodes=9)
        self.assertIs(data["a"], data["b"])

    def test_shared_container_identity_preserved(self):
        text = "x: &x {k: 1}\na: *x\nb: *x\n"
        data = yaml.safe_load(text, max_expanded_nodes=13)
        self.assertIs(data["x"], data["a"])
        self.assertIs(data["a"], data["b"])

    def test_deep_alias_chain_counts_each_expansion(self):
        text = "l1: &l1 [x]\nl2: &l2 [*l1, *l1]\n"
        # root(1) + [l1 key, seq, x](3) + [l2 key, seq, 2*(seq+x)](6) = 10
        self.assertEqual(expanded_count(text), 10)
        yaml.safe_load(text, max_expanded_nodes=10)
        with self.assertRaises(yaml.YAMLError):
            yaml.safe_load(text, max_expanded_nodes=9)


# ---------------------------------------------------------------------------
# 4. Merge key counting rules
# ---------------------------------------------------------------------------

class TestMergeCounting(unittest.TestCase):
    def test_single_merge_source(self):
        text = (
            "base: &b\n"
            "  x: 1\n"
            "  y: 2\n"
            "recv:\n"
            "  <<: *b\n"
            "  z: 3\n"
        )
        # root(1) + [base, map, x,1, y,2](6) + [recv, map, merged x,1,y,2,
        # z,3](8) = 15; the '<<' key itself and the source map's own node
        # are not charged at the merge position.
        self.assertEqual(expanded_count(text), 15)
        data = yaml.safe_load(text, max_expanded_nodes=15)
        self.assertEqual(data["recv"], {"x": 1, "y": 2, "z": 3})
        with self.assertRaises(yaml.YAMLError):
            yaml.safe_load(text, max_expanded_nodes=14)

    def test_overridden_entries_count_too(self):
        text = "base: &b {x: 1}\nrecv:\n  <<: *b\n  x: 9\n"
        # The merged x:1 is charged even though the explicit x:9 wins.
        self.assertEqual(expanded_count(text), 11)
        data = yaml.safe_load(text, max_expanded_nodes=11)
        self.assertEqual(data["recv"]["x"], 9)
        with self.assertRaises(yaml.YAMLError):
            yaml.safe_load(text, max_expanded_nodes=10)

    def test_merge_list_sequence_not_charged(self):
        text = (
            "b1: &b1 {k: first, only1: x}\n"
            "b2: &b2 {k: second, only2: y}\n"
            "recv:\n"
            "  <<: [*b1, *b2]\n"
        )
        # The [ ... ] merge sequence itself is not charged; each source's
        # contents are (b1: 4, b2: 4).
        self.assertEqual(expanded_count(text), 23)
        yaml.safe_load(text, max_expanded_nodes=23)
        with self.assertRaises(yaml.YAMLError):
            yaml.safe_load(text, max_expanded_nodes=22)

    def test_nested_merge_recursion(self):
        text = (
            "inner: &inner {pw: deep}\n"
            "outer: &outer\n"
            "  <<: *inner\n"
            "  o: 1\n"
            "mid:\n"
            "  <<: *outer\n"
        )
        # mid's merge recursively expands outer's own merge of inner.
        self.assertEqual(expanded_count(text), 17)
        data = yaml.safe_load(text, max_expanded_nodes=17)
        self.assertEqual(data["mid"]["pw"], "deep")
        with self.assertRaises(yaml.YAMLError):
            yaml.safe_load(text, max_expanded_nodes=16)

    def test_plain_string_merge_key_counts_normally(self):
        text = '"<<": 1\n'
        self.assertEqual(expanded_count(text), 3)
        self.assertEqual(
            yaml.safe_load(text, max_expanded_nodes=3), {"<<": 1}
        )
        with self.assertRaises(yaml.YAMLError):
            yaml.safe_load(text, max_expanded_nodes=2)

    def test_merge_priority_preserved_after_pass(self):
        text = (
            "b1: &b1 {k: first, only1: x}\n"
            "b2: &b2 {k: second, only2: y}\n"
            "recv:\n"
            "  <<: [*b1, *b2]\n"
            "  only2: explicit\n"
        )
        data = yaml.safe_load(text, max_expanded_nodes=25)
        self.assertEqual(data["recv"]["k"], "first")       # earlier source
        self.assertEqual(data["recv"]["only2"], "explicit")  # explicit wins
        self.assertEqual(data["recv"]["only1"], "x")

    def test_invalid_merge_value_still_fails_construction(self):
        text = "foo: bar\n<<: baz\n"
        self.assertEqual(expanded_count(text), 4)
        # Within budget: the invalid merge fails later, at construction.
        with self.assertRaises(yaml.YAMLError):
            yaml.safe_load(text, max_expanded_nodes=4)
        # Over budget: the budget check fails first.  Both are YAMLError.
        with self.assertRaises(yaml.YAMLError):
            yaml.safe_load(text, max_expanded_nodes=3)


# ---------------------------------------------------------------------------
# 5. Expansion cycles -> yaml.YAMLError (only when a budget is set)
# ---------------------------------------------------------------------------

class TestExpansionCycles(unittest.TestCase):
    HUGE = 10 ** 6

    def test_alias_cycle_load(self):
        with self.assertRaises(yaml.YAMLError):
            yaml.safe_load("a: &a\n  - *a\n", max_expanded_nodes=self.HUGE)

    def test_mapping_alias_cycle_load(self):
        with self.assertRaises(yaml.YAMLError):
            yaml.safe_load("a: &a\n  k: *a\n", max_expanded_nodes=self.HUGE)

    def test_self_merge_cycle_load(self):
        with self.assertRaises(yaml.YAMLError):
            yaml.safe_load("a: &a\n  <<: *a\n", max_expanded_nodes=self.HUGE)

    def test_indirect_merge_cycle_load(self):
        text = "a: &a\n  <<: *b\nb: &b\n  <<: *a\n"
        with self.assertRaises(yaml.YAMLError):
            yaml.safe_load(text, max_expanded_nodes=self.HUGE)

    def test_without_budget_alias_cycle_still_loads(self):
        # Legacy behavior is unchanged when no budget is given.
        data = yaml.safe_load("a: &a\n  - *a\n")
        self.assertIs(data["a"][0], data["a"])

    def test_dump_cycle_rejected_before_any_write(self):
        data = []
        data.append(data)
        out = RecordingStream()
        with self.assertRaises(yaml.YAMLError):
            yaml.safe_dump(data, out, max_expanded_nodes=1000)
        self.assertEqual(out.write_calls, 0)
        self.assertEqual(out.getvalue(), "")
        # Without a budget the same cyclic data dumps fine (legacy).
        self.assertIn("&id001", yaml.safe_dump(data))


# ---------------------------------------------------------------------------
# 6. A rejected document never reaches the constructors
# ---------------------------------------------------------------------------

class TestNoConstructorOnRejection(unittest.TestCase):
    TAG = "!budgetprobe"

    def setUp(self):
        self.calls = []

        def constructor(loader, node):
            self.calls.append(node.value)
            return "constructed:%s" % node.value

        yaml.add_constructor(self.TAG, constructor, Loader=yaml.SafeLoader)

    def tearDown(self):
        yaml.SafeLoader.yaml_constructors.pop(self.TAG, None)

    def test_rejected_document_calls_no_constructor(self):
        # 'x: !budgetprobe secret\ny: [1, 2, 3]\n' expands to 8 nodes.
        with self.assertRaises(yaml.YAMLError):
            yaml.safe_load(
                "x: !budgetprobe secret\ny: [1, 2, 3]\n",
                max_expanded_nodes=7,
            )
        self.assertEqual(self.calls, [])

    def test_accepted_document_constructs_normally(self):
        data = yaml.safe_load(
            "x: !budgetprobe secret\ny: [1, 2, 3]\n",
            max_expanded_nodes=8,
        )
        self.assertEqual(data, {"x": "constructed:secret", "y": [1, 2, 3]})
        self.assertEqual(self.calls, ["secret"])

    def test_safe_loader_get_data_calls_no_constructor_on_rejection(self):
        loader = yaml.SafeLoader(
            "x: !budgetprobe secret\n", max_expanded_nodes=2
        )
        try:
            with self.assertRaises(yaml.YAMLError):
                loader.get_data()
        finally:
            loader.dispose()
        self.assertEqual(self.calls, [])


# ---------------------------------------------------------------------------
# 7. yaml.SafeLoader(stream, max_expanded_nodes=N) directly
# ---------------------------------------------------------------------------

class TestSafeLoaderDirect(unittest.TestCase):
    def test_get_single_data_enforces_budget(self):
        loader = yaml.SafeLoader("x: [1, 2]\n", max_expanded_nodes=4)
        try:
            with self.assertRaises(yaml.YAMLError):
                loader.get_single_data()
        finally:
            loader.dispose()
        loader = yaml.SafeLoader("x: [1, 2]\n", max_expanded_nodes=5)
        try:
            self.assertEqual(loader.get_single_data(), {"x": [1, 2]})
        finally:
            loader.dispose()

    def test_get_data_enforces_budget_per_document(self):
        loader = yaml.SafeLoader(
            "a: 1\n---\nb: [1, 2]\n", max_expanded_nodes=3
        )
        try:
            self.assertEqual(loader.get_data(), {"a": 1})   # 3 nodes: ok
            with self.assertRaises(yaml.YAMLError):
                loader.get_data()                           # 5 nodes: no
        finally:
            loader.dispose()

    def test_budget_validated_at_construction(self):
        with self.assertRaises(ValueError):
            yaml.SafeLoader("a: 1\n", max_expanded_nodes=True)
        with self.assertRaises(ValueError):
            yaml.SafeLoader("a: 1\n", max_expanded_nodes=0)


# ---------------------------------------------------------------------------
# 8. safe_load_all: per-document budgets on a forward-only stream
# ---------------------------------------------------------------------------

class TestSafeLoadAll(unittest.TestCase):
    DOCS = "a: 1\n---\nb: [1, 2]\n---\nc: 3\n"

    def test_each_document_counted_separately(self):
        # Counts are 3, 5 and 3: a shared budget of 5 fits every document.
        self.assertEqual(
            list(yaml.safe_load_all(self.DOCS, max_expanded_nodes=5)),
            [{"a": 1}, {"b": [1, 2]}, {"c": 3}],
        )

    def test_forward_only_stream(self):
        stream = ForwardOnlyStream(["a: 1\n", "---\n", "b: [1, 2]\n"])
        documents = yaml.safe_load_all(stream, max_expanded_nodes=5)
        self.assertEqual(list(documents), [{"a": 1}, {"b": [1, 2]}])

    def test_documents_delivered_on_demand(self):
        # The second document is not even valid YAML; the first one is
        # still delivered before the failure surfaces.
        documents = yaml.safe_load_all(
            ForwardOnlyStream(["a: 1\n", "---\n", "b: [1, 2\n"]),
            max_expanded_nodes=50,
        )
        self.assertEqual(next(documents), {"a": 1})
        with self.assertRaises(yaml.YAMLError):
            next(documents)

    def test_later_budget_failure_keeps_returned_documents(self):
        documents = yaml.safe_load_all(
            ForwardOnlyStream(["a: 1\n", "---\n", "b: [1, 2]\n"]),
            max_expanded_nodes=3,
        )
        first = next(documents)
        self.assertEqual(first, {"a": 1})
        with self.assertRaises(yaml.YAMLError):
            next(documents)
        # The already-returned document is unaffected.
        self.assertEqual(first, {"a": 1})

    def test_returns_generator_lazily(self):
        # Calling safe_load_all must not consume the stream: no error is
        # raised before the first next() even for invalid YAML.
        documents = yaml.safe_load_all("a: 1\n---\nb: [1, 2\n",
                                       max_expanded_nodes=50)
        self.assertTrue(hasattr(documents, "__next__"))
        self.assertEqual(next(documents), {"a": 1})
        with self.assertRaises(yaml.YAMLError):
            next(documents)


# ---------------------------------------------------------------------------
# 9. safe_dump: budget on the YAML that would actually be emitted
# ---------------------------------------------------------------------------

class TestSafeDumpBudget(unittest.TestCase):
    def test_counts_what_would_be_emitted(self):
        self.assertEqual(expanded_count(yaml.safe_dump({"a": 1})), 3)
        self.assertEqual(yaml.safe_dump({"a": 1}, max_expanded_nodes=3),
                         "a: 1\n")
        with self.assertRaises(yaml.YAMLError):
            yaml.safe_dump({"a": 1}, max_expanded_nodes=2)

    def test_rejection_never_calls_stream_write(self):
        out = RecordingStream()
        with self.assertRaises(yaml.YAMLError):
            yaml.safe_dump({"a": [1, 2]}, out, max_expanded_nodes=4)
        self.assertEqual(out.write_calls, 0)
        self.assertEqual(out.getvalue(), "")

    def test_stream_success_returns_none_and_writes(self):
        out = RecordingStream()
        result = yaml.safe_dump({"a": [1, 2]}, out, max_expanded_nodes=5)
        self.assertIsNone(result)
        self.assertEqual(out.getvalue(), "a:\n- 1\n- 2\n")
        self.assertGreaterEqual(out.write_calls, 1)

    def test_no_stream_returns_string(self):
        text = yaml.safe_dump({"a": [1, 2]}, max_expanded_nodes=5)
        self.assertIsInstance(text, str)
        self.assertEqual(yaml.safe_load(text), {"a": [1, 2]})

    def test_aliases_preserved_and_counted_expanded(self):
        shared = [1, 2]
        data = {"a": shared, "b": shared}
        text = yaml.safe_dump(data, max_expanded_nodes=9)
        self.assertIn("&id001", text)   # existing alias relationship kept
        self.assertIn("*id001", text)
        with self.assertRaises(yaml.YAMLError):
            yaml.safe_dump(data, max_expanded_nodes=8)
        # The emitted YAML passes the same budget when read back, and the
        # alias identity survives the round trip.
        back = yaml.safe_load(text, max_expanded_nodes=9)
        self.assertIs(back["a"], back["b"])

    def test_roundtrip_with_same_budget(self):
        shared = {"k": [1, 2]}
        samples = [
            {"a": 1},
            {"list": [1, 2, {"x": "y"}]},
            {"a": shared, "b": shared},
            "scalar",
            [1, [2, [3]]],
            {"<<": "not-a-merge"},   # plain string key stays a normal key
        ]
        for data in samples:
            with self.subTest(data=data):
                text = yaml.safe_dump(data)
                count = expanded_count(text)
                # Write side passes at exactly the emitted count ...
                self.assertEqual(
                    yaml.safe_dump(data, max_expanded_nodes=count), text
                )
                # ... and the emitted YAML reads back under the same N.
                self.assertEqual(
                    yaml.safe_load(text, max_expanded_nodes=count),
                    yaml.safe_load(text),
                )
                if count > 1:  # count-1 must stay a valid (>=1) budget
                    with self.assertRaises(yaml.YAMLError):
                        yaml.safe_dump(data, max_expanded_nodes=count - 1)
                    with self.assertRaises(yaml.YAMLError):
                        yaml.safe_load(text, max_expanded_nodes=count - 1)

    def test_dump_kwargs_still_supported(self):
        text = yaml.safe_dump(
            {"a": [1]}, max_expanded_nodes=10, default_flow_style=False
        )
        self.assertEqual(text, "a:\n- 1\n")


# ---------------------------------------------------------------------------
# 10. Budget combined with redact_paths / require_redacted
# ---------------------------------------------------------------------------

class TestRedactionCombinations(unittest.TestCase):
    SRC = "d: &d\n  pw: secret\nr:\n  <<: *d\n"
    PATHS = (("d", "pw"), ("r", "pw"))
    REDACTED = yaml.safe_dump(SRC, redact_paths=PATHS)
    # The redacted YAML expands to 9 nodes:
    # root(1) + [d, map, pw, '[REDACTED]'](4) + [r, map, merged pw+val](4).
    REDACTED_COUNT = 9

    def test_redacted_count_sanity(self):
        self.assertEqual(expanded_count(self.REDACTED), self.REDACTED_COUNT)

    def test_redact_dump_budget_counts_the_redacted_yaml(self):
        out = yaml.safe_dump(
            self.SRC,
            redact_paths=self.PATHS,
            max_expanded_nodes=self.REDACTED_COUNT,
        )
        self.assertEqual(out, self.REDACTED)
        with self.assertRaises(yaml.YAMLError):
            yaml.safe_dump(
                self.SRC,
                redact_paths=self.PATHS,
                max_expanded_nodes=self.REDACTED_COUNT - 1,
            )

    def test_redact_dump_rejection_writes_nothing(self):
        out = RecordingStream()
        with self.assertRaises(yaml.YAMLError):
            yaml.safe_dump(
                self.SRC,
                out,
                redact_paths=self.PATHS,
                max_expanded_nodes=self.REDACTED_COUNT - 1,
            )
        self.assertEqual(out.write_calls, 0)
        self.assertEqual(out.getvalue(), "")

    def test_require_redacted_load_needs_both_checks_to_pass(self):
        # Both checks pass -> ordinary safe-loaded data.
        data = yaml.safe_load(
            self.REDACTED,
            require_redacted=self.PATHS,
            max_expanded_nodes=self.REDACTED_COUNT,
        )
        self.assertEqual(data["r"]["pw"], "[REDACTED]")
        # Redaction valid but over budget -> YAMLError.
        with self.assertRaises(yaml.YAMLError):
            yaml.safe_load(
                self.REDACTED,
                require_redacted=self.PATHS,
                max_expanded_nodes=self.REDACTED_COUNT - 1,
            )
        # Within budget but redaction broken -> YAMLError.
        tampered = self.REDACTED.replace("'[REDACTED]'", "leaked-secret")
        with self.assertRaises(yaml.YAMLError):
            yaml.safe_load(
                tampered,
                require_redacted=self.PATHS,
                max_expanded_nodes=self.REDACTED_COUNT,
            )


# ---------------------------------------------------------------------------
# 11. Regression tests on the repository's merge fixtures
# ---------------------------------------------------------------------------

class TestMergeFixtures(unittest.TestCase):
    def test_construct_merge_fixture(self):
        text = fixture("construct-merge.data")
        # Hand-counted expansion: root sequence(1) + four anchored maps
        # (5+5+3+3) + explicit map(9) + one-source merge(9) + two-source
        # merge(9) + three-source override merge(13) = 57.
        self.assertEqual(expanded_count(text), 57)
        data = yaml.safe_load(text, max_expanded_nodes=57)
        self.assertEqual(data, yaml.safe_load(text))
        expected = {"x": 1, "y": 2, "r": 10, "label": "center/big"}
        for merged in data[4:]:
            self.assertEqual(merged, expected)
        with self.assertRaises(yaml.YAMLError):
            yaml.safe_load(text, max_expanded_nodes=56)

    def test_merge_scalar_fixture(self):
        # '- <<' is a merge-tagged *scalar item*, not a mapping key: it
        # counts as an ordinary scalar (sequence + scalar = 2 nodes).
        text = fixture("merge.data")
        self.assertEqual(expanded_count(text), 2)
        # Within budget the document still fails at construction (SafeLoader
        # has no constructor for a bare merge scalar) ...
        with self.assertRaises(yaml.YAMLError):
            yaml.safe_load(text, max_expanded_nodes=2)
        # ... and a tighter budget refuses it even earlier.
        with self.assertRaises(yaml.YAMLError):
            yaml.safe_load(text, max_expanded_nodes=1)

    def test_duplicate_merge_key_fixture(self):
        text = fixture("duplicate-merge-key.former-loader-error.data")
        # root(1) + merged {x,y}(4) + foo/bar(2) + merged {z,t}(4) = 11;
        # both '<<' keys expand, the inline source maps are not charged.
        self.assertEqual(expanded_count(text), 11)
        data = yaml.safe_load(text, max_expanded_nodes=11)
        self.assertEqual(
            data, {"x": 1, "y": 2, "foo": "bar", "z": 3, "t": 4}
        )
        with self.assertRaises(yaml.YAMLError):
            yaml.safe_load(text, max_expanded_nodes=10)

    def test_invalid_merge_fixtures(self):
        cases = {
            "invalid-merge-1.loader-error": 4,   # foo/bar + scalar source
            "invalid-merge-2.loader-error": 10,  # foo/bar + mixed merge list
        }
        for name, count in cases.items():
            with self.subTest(name=name):
                text = fixture(name)
                self.assertEqual(expanded_count(text), count)
                # Within budget: construction rejects the merge (YAMLError).
                with self.assertRaises(yaml.YAMLError):
                    yaml.safe_load(text, max_expanded_nodes=count)
                # Over budget: the budget check rejects it first.
                with self.assertRaises(yaml.YAMLError):
                    yaml.safe_load(text, max_expanded_nodes=count - 1)


# ---------------------------------------------------------------------------
# 12. Read/write budget usage (读写预算用法): one budget shared by both sides
# ---------------------------------------------------------------------------

class TestReadWriteBudgetUsage(unittest.TestCase):
    def test_sender_receiver_share_one_budget(self):
        # 发件方：带预算写出——超限或成环时接收流一个字符也收不到。
        config = {
            "defaults": {"timeout": 30, "retries": 3},
            "service": {"name": "api"},
        }
        config["service"]["limits"] = config["defaults"]  # 容器别名共享
        emitted = yaml.safe_dump(config)  # 先确定实际输出的展开节点数
        budget = expanded_count(emitted)

        out = RecordingStream()
        result = yaml.safe_dump(config, stream=out, max_expanded_nodes=budget)
        self.assertIsNone(result)
        self.assertEqual(out.getvalue(), emitted)

        # 收件方：用同一预算读回——沿引用逐处展开计数，恰好 N 个节点放行。
        received = yaml.safe_load(
            ForwardOnlyStream([out.getvalue()]), max_expanded_nodes=budget
        )
        self.assertIs(received["service"]["limits"], received["defaults"])
        self.assertEqual(received["service"]["name"], "api")
        # 同一文档、少一个节点的预算：读写两侧都必须拒绝。
        with self.assertRaises(yaml.YAMLError):
            yaml.safe_dump(config, max_expanded_nodes=budget - 1)
        with self.assertRaises(yaml.YAMLError):
            yaml.safe_load(emitted, max_expanded_nodes=budget - 1)

    def test_multi_document_stream_shared_budget(self):
        # 发件方逐份写出，收件方用同一预算逐份验收（每份单独计数）。
        documents = [{"a": 1}, {"b": [1, 2]}, "plain"]
        budget = max(
            expanded_count(yaml.safe_dump(doc)) for doc in documents
        )
        stream = "---\n".join(yaml.safe_dump(doc) for doc in documents)
        received = list(yaml.safe_load_all(
            ForwardOnlyStream([stream]), max_expanded_nodes=budget
        ))
        self.assertEqual(received, documents)

    def test_demo_config_end_to_end(self):
        # 仓库自带的脱敏交付物：发件预算与验收预算共用同一 N。
        sys.path.insert(0, DEMO_DIR)
        import redaction_paths  # noqa: E402

        with open(os.path.join(DEMO_DIR, "config.yaml"),
                  encoding="utf-8") as handle:
            source = handle.read()
        with open(os.path.join(DEMO_DIR, "config.redacted.yaml"),
                  encoding="utf-8") as handle:
            artifact = handle.read()

        budget = expanded_count(artifact)
        self.assertEqual(budget, 121)  # regression anchor for the artifact

        # 发件：预算核对的是脱敏后的 YAML，产物与交付物逐字节一致。
        redacted = yaml.safe_dump(
            source, redact_paths=redaction_paths.PATHS,
            max_expanded_nodes=budget,
        )
        self.assertEqual(redacted, artifact)
        with self.assertRaises(yaml.YAMLError):
            yaml.safe_dump(
                source, redact_paths=redaction_paths.PATHS,
                max_expanded_nodes=budget - 1,
            )

        # 收件：require_redacted 与预算两项都通过才返回数据。
        accepted = yaml.safe_load(
            ForwardOnlyStream([artifact]),
            require_redacted=redaction_paths.PATHS,
            max_expanded_nodes=budget,
        )
        self.assertEqual(accepted["admin_token"], "[REDACTED]")
        self.assertEqual(
            accepted["staging"]["database"]["password"], "[REDACTED]"
        )
        self.assertEqual(accepted["backup_contact"], "ops@example.com")
        with self.assertRaises(yaml.YAMLError):
            yaml.safe_load(
                artifact,
                require_redacted=redaction_paths.PATHS,
                max_expanded_nodes=budget - 1,
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
