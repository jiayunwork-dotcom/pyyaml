#!/usr/bin/env python3
"""Comprehensive tests for the yaml.safe_dump(redact_paths=...) and
yaml.safe_load(require_redacted=...) extension.

Runs with the standard library only (unittest):

    python3 /workspace/test_redact.py

It is also collectable by pytest (test_* methods / TestCase classes).
The bundled PyYAML source lives in /workspace/lib and is inserted on
sys.path before importing yaml.
"""

import io
import os
import subprocess
import sys
import unittest

WORKSPACE = os.path.dirname(os.path.abspath(__file__))
LIB = os.path.join(WORKSPACE, "lib")
for _p in (LIB, WORKSPACE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import yaml  # noqa: E402
from yaml.nodes import MappingNode, ScalarNode, SequenceNode  # noqa: E402
import redact_yaml  # noqa: E402

REDACTED = "[REDACTED]"
MERGE_TAG = "tag:yaml.org,2002:merge"
STR_TAG = "tag:yaml.org,2002:str"


# ---------------------------------------------------------------------------
# Node-level helpers (the bundled composer resolves aliases to shared objects)
# ---------------------------------------------------------------------------

def compose(text):
    return yaml.compose(text, Loader=yaml.SafeLoader)


def root_map(text):
    node = compose(text)
    assert isinstance(node, MappingNode), type(node)
    return node


def direct_value(mapping, key):
    """Value node of an explicit ordinary key in a mapping node."""
    for k, v in mapping.value:
        if isinstance(k, ScalarNode) and k.tag == STR_TAG and k.value == key:
            return v
    raise KeyError(key)


def find_pair(mapping, key):
    for pair in mapping.value:
        k = pair[0]
        if isinstance(k, ScalarNode) and k.tag == STR_TAG and k.value == key:
            return pair
    raise KeyError(key)


def mapping_by_key(root, key):
    return direct_value(root, key)


def count_marker_tokens(text):
    return text.count(REDACTED)


# ---------------------------------------------------------------------------
# 1. Backward compatibility: new argument omitted / None -> old behavior
# ---------------------------------------------------------------------------

class TestBackwardCompatibility(unittest.TestCase):
    def test_safe_dump_unchanged(self):
        self.assertEqual(yaml.safe_dump({"a": 1}), "a: 1\n")
        self.assertEqual(
            yaml.safe_dump({"a": 1}, redact_paths=None), "a: 1\n"
        )

    def test_safe_load_unchanged(self):
        self.assertEqual(yaml.safe_load("a: 1\n"), {"a": 1})
        self.assertEqual(
            yaml.safe_load("a: 1\n", require_redacted=None), {"a": 1}
        )

    def test_normal_stream_dump_returns_none(self):
        buf = io.StringIO()
        self.assertIsNone(yaml.safe_dump({"a": 1}, buf))
        self.assertEqual(buf.getvalue(), "a: 1\n")

    def test_string_source_with_none_paths_is_dumped_as_string(self):
        # redact_paths=None must take the ordinary path: the YAML *string*
        # is just a Python str and gets quoted by safe_dump.
        out = yaml.safe_dump("a: 1\n", redact_paths=None)
        self.assertEqual(yaml.safe_load(out), "a: 1\n")

    def test_shim_matches_package(self):
        self.assertIs(redact_yaml.yaml, yaml)
        self.assertIs(
            redact_yaml.redact_dump, yaml.redact.redact_dump
        )
        self.assertIs(
            redact_yaml.verify_redacted_load,
            yaml.redact.verify_redacted_load,
        )


# ---------------------------------------------------------------------------
# 2. Path parameter contract -> ValueError
# ---------------------------------------------------------------------------

VALID_DOC = (
    "a: 1\n"
    "b: secret\n"
    "items:\n"
    "  - name: x\n"
    "  - name: y\n"
)
VALID_PATHS = (("b",), ("items", 0, "name"))
VALID_REDACTED = yaml.safe_dump(VALID_DOC, redact_paths=VALID_PATHS)

BAD_PATHS = [
    (),                                  # empty outer tuple
    [("b",)],                            # outer must be tuple
    (["b"],),                            # each path must be tuple
    ("b",),                              # a path must itself be a tuple
    ((),),                               # empty path tuple
    (("b", True),),                      # bool element
    (("b", False),),                     # bool element (still int subclass)
    (("b", -1),),                        # negative index
    (("b", 1.0),),                       # float element
    (("b", None),),                      # None element
    (("b", object()),),                  # unsupported element type
    ("not-a-tuple",),                    # path is str
]


class TestPathParameterValidation(unittest.TestCase):
    def test_bad_paths_dump(self):
        for bad in BAD_PATHS:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    yaml.safe_dump(VALID_DOC, redact_paths=bad)

    def test_bad_paths_load(self):
        for bad in BAD_PATHS:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    yaml.safe_load(
                        VALID_REDACTED, require_redacted=bad
                    )

    def test_valid_path_shapes_accepted(self):
        for paths in [
            (("b",),),
            (("items", 0, "name"),),
            (("items", 1, "name"), ("b",)),
        ]:
            out = yaml.safe_dump(VALID_DOC, redact_paths=paths)
            self.assertIsInstance(out, str)
            yaml.safe_load(out, require_redacted=paths)

    def test_none_is_opt_out_not_validation(self):
        # Already covered in compat, but explicit: None never raises.
        self.assertEqual(yaml.safe_dump({"x": 1}, redact_paths=None), "x: 1\n")
        self.assertEqual(
            yaml.safe_load("x: 1\n", require_redacted=None), {"x": 1}
        )


# ---------------------------------------------------------------------------
# 3. Document grammar / structural constraints -> yaml.YAMLError
# ---------------------------------------------------------------------------

class TestDocumentConstraints(unittest.TestCase):
    def assertYAMLErrorBoth(self, text, paths=(("a",),)):
        with self.subTest(mode="dump"):
            with self.assertRaises(yaml.YAMLError):
                yaml.safe_dump(text, redact_paths=paths)
        with self.subTest(mode="load"):
            with self.assertRaises(yaml.YAMLError):
                yaml.safe_load(text, require_redacted=paths)

    def test_multiple_documents_rejected(self):
        self.assertYAMLErrorBoth("a: 1\n---\nb: 2\n")
        with self.assertRaises(yaml.YAMLError):
            yaml.safe_dump("a: 1\n...\n---\nb: 2\n", redact_paths=(("a",),))

    def test_empty_document_rejected(self):
        with self.assertRaises(yaml.YAMLError):
            yaml.safe_dump("", redact_paths=(("a",),))
        with self.assertRaises(yaml.YAMLError):
            yaml.safe_load("   \n# comment\n", require_redacted=(("a",),))

    def test_duplicate_plain_keys_rejected(self):
        self.assertYAMLErrorBoth("a: 1\na: 2\n")

    def test_two_merge_keys_rejected(self):
        text = (
            "m: &m {x: 1}\n"
            "r:\n"
            "  <<: *m\n"
            "  <<: *m\n"
        )
        with self.assertRaises(yaml.YAMLError):
            yaml.safe_dump(text, redact_paths=(("m", "x"),))

    def test_merge_cycle_rejected(self):
        text = "a: &a\n  <<: *a\n"
        with self.assertRaises(yaml.YAMLError):
            yaml.safe_dump(text, redact_paths=(("a", "x"),))
        with self.assertRaises(yaml.YAMLError):
            yaml.safe_load(text, require_redacted=(("a", "x"),))

    def test_merge_source_scalar_rejected(self):
        self.assertYAMLErrorBoth("r: {<<: hello}\n", paths=(("r",),))

    def test_merge_list_with_non_mapping_rejected(self):
        self.assertYAMLErrorBoth(
            "r:\n  <<: [hello, 1]\n", paths=(("r",),)
        )

    def test_non_string_mapping_keys_rejected(self):
        self.assertYAMLErrorBoth("1: x\n", paths=(("1",),))
        self.assertYAMLErrorBoth("true: x\n", paths=(("true",),))
        self.assertYAMLErrorBoth("null: x\n", paths=(("null",),))

    def test_disallowed_tags_rejected(self):
        self.assertYAMLErrorBoth("d: 2024-01-01\n", paths=(("d",),))
        self.assertYAMLErrorBoth(
            "b: !!binary SGVsbG8=\n", paths=(("b",),)
        )
        self.assertYAMLErrorBoth(
            "x: !custom-thing value\n", paths=(("x",),)
        )
        self.assertYAMLErrorBoth(
            "x: !!python/object/apply:os.system ['echo hi']\n",
            paths=(("x",),),
        )

    def test_syntax_error_is_yamlerror(self):
        with self.assertRaises(yaml.YAMLError):
            yaml.safe_dump("a: [1, 2\n", redact_paths=(("a",),))

    def test_yamlerror_is_not_valueerror(self):
        self.assertFalse(issubclass(yaml.YAMLError, ValueError))


# ---------------------------------------------------------------------------
# 4. Path resolution against the document -> ValueError
# ---------------------------------------------------------------------------

class TestPathResolutionErrors(unittest.TestCase):
    DOC = (
        "obj:\n"
        "  name: x\n"
        "scalar: hello\n"
        "items:\n"
        "  - name: a\n"
        "  - name: b\n"
    )

    def test_missing_key(self):
        with self.assertRaises(ValueError):
            yaml.safe_dump(self.DOC, redact_paths=(("nope",),))

    def test_string_key_into_scalar(self):
        with self.assertRaises(ValueError):
            yaml.safe_dump(self.DOC, redact_paths=(("scalar", "x"),))

    def test_string_key_into_list(self):
        with self.assertRaises(ValueError):
            yaml.safe_dump(self.DOC, redact_paths=(("items", "name"),))

    def test_int_index_into_mapping(self):
        with self.assertRaises(ValueError):
            yaml.safe_dump(self.DOC, redact_paths=(("obj", 0),))

    def test_index_out_of_range_mid_path(self):
        with self.assertRaises(ValueError):
            yaml.safe_dump(
                self.DOC, redact_paths=(("items", 5, "name"),)
            )

    def test_path_ending_with_index(self):
        with self.assertRaises(ValueError):
            yaml.safe_dump(self.DOC, redact_paths=(("items", 0),))

    def test_path_ending_on_container(self):
        with self.assertRaises(ValueError):
            yaml.safe_dump(self.DOC, redact_paths=(("obj",),))

    def test_path_ending_on_list(self):
        with self.assertRaises(ValueError):
            yaml.safe_dump(self.DOC, redact_paths=(("items",),))

    def test_load_also_reports_path_defects_as_value_error(self):
        redacted = yaml.safe_dump(
            self.DOC, redact_paths=(("obj", "name"),)
        )
        with self.assertRaises(ValueError):
            yaml.safe_load(
                redacted, require_redacted=(("missing",),)
            )


# ---------------------------------------------------------------------------
# 5. Core redaction semantics
# ---------------------------------------------------------------------------

class TestRedactionSemantics(unittest.TestCase):
    def test_basic_string_return_and_verify(self):
        src = "a: 1\nb: secret\n"
        out = yaml.safe_dump(src, redact_paths=(("b",),))
        self.assertIsInstance(out, str)
        self.assertIn("'" + REDACTED + "'", out)
        data = yaml.safe_load(out, require_redacted=(("b",),))
        self.assertEqual(data, {"a": 1, "b": REDACTED})
        # Verification returns ordinary safe-load data equal to plain load.
        self.assertEqual(data, yaml.safe_load(out))

    def test_stream_keyword_and_positional(self):
        src = "b: secret\n"
        for kwargs in (
            {"redact_paths": (("b",),)},
        ):
            buf = io.StringIO()
            ret = yaml.safe_dump(src, stream=buf, **kwargs)
            self.assertIsNone(ret)
            self.assertEqual(buf.getvalue(), yaml.safe_dump(src, **kwargs))

        buf = io.StringIO()
        ret = yaml.safe_dump(src, buf, redact_paths=(("b",),))
        self.assertIsNone(ret)
        self.assertIn(REDACTED, buf.getvalue())

    def test_failure_writes_nothing_to_stream(self):
        buf = io.StringIO()
        buf.write("KEEP-ME")
        # Document failure.
        with self.assertRaises(yaml.YAMLError):
            yaml.safe_dump(
                "a: 1\n---\nb: 2\n", buf, redact_paths=(("a",),)
            )
        self.assertEqual(buf.getvalue(), "KEEP-ME")
        # Path failure (resolution).
        with self.assertRaises(ValueError):
            yaml.safe_dump(
                "a: 1\n", buf, redact_paths=(("missing",),)
            )
        self.assertEqual(buf.getvalue(), "KEEP-ME")
        # Bad paths shape.
        with self.assertRaises(ValueError):
            yaml.safe_dump("a: 1\n", buf, redact_paths=())
        self.assertEqual(buf.getvalue(), "KEEP-ME")

    def test_merge_declaration_redacted_everywhere(self):
        src = (
            "defaults: &d\n"
            "  password: hunter2\n"
            "  port: 8080\n"
            "prod:\n"
            "  <<: *d\n"
            "  host: prod\n"
            "staging:\n"
            "  <<: *d\n"
        )
        paths = (
            ("defaults", "password"),
            ("prod", "password"),
            ("staging", "password"),
        )
        out = yaml.safe_dump(src, redact_paths=paths)
        # All three paths resolve to the SAME declaration -> one marker.
        self.assertEqual(count_marker_tokens(out), 1)
        data = yaml.safe_load(out, require_redacted=paths)
        self.assertEqual(data["defaults"]["password"], REDACTED)
        self.assertEqual(data["prod"]["password"], REDACTED)
        self.assertEqual(data["staging"]["password"], REDACTED)
        # Untouched declaration keeps its value.
        self.assertEqual(data["defaults"]["port"], 8080)
        self.assertEqual(data["prod"]["host"], "prod")
        # The merge structure and receiver/source are still in the text.
        self.assertIn("<<:", out)
        self.assertTrue(out.count("<<:") >= 2)
        node = root_map(out)
        prod = direct_value(node, "prod")
        merge_pair = [p for p in prod.value if isinstance(p[0], ScalarNode)
                      and p[0].tag == MERGE_TAG][0]
        source_map = merge_pair[1]
        pw = direct_value(source_map, "password")
        self.assertIsInstance(pw, ScalarNode)
        self.assertEqual(pw.value, REDACTED)
        self.assertEqual(pw.tag, STR_TAG)

    def test_multiple_paths_same_declaration_replace_once(self):
        src = "d: &d\n  k: secret\nr:\n  <<: *d\n"
        out = yaml.safe_dump(
            src,
            redact_paths=(("d", "k"), ("r", "k")),
        )
        self.assertEqual(count_marker_tokens(out), 1)
        data = yaml.safe_load(out, require_redacted=(("d", "k"), ("r", "k")))
        self.assertEqual(data["d"]["k"], REDACTED)
        self.assertEqual(data["r"]["k"], REDACTED)

    def test_explicit_key_overrides_inherited_but_source_preserved(self):
        src = (
            "d: &d\n"
            "  k: secret-default\n"
            "r:\n"
            "  <<: *d\n"
            "  k: explicit-keep\n"
        )
        # Redact the declaring source.
        out = yaml.safe_dump(src, redact_paths=(("d", "k"),))
        data = yaml.safe_load(out)
        self.assertEqual(data["d"]["k"], REDACTED)
        # Receiver's own explicit declaration is untouched and still wins.
        self.assertEqual(data["r"]["k"], "explicit-keep")
        # Merge receiver/source/order preserved at node level even though the
        # source key is shadowed by the explicit key.
        node = root_map(out)
        r = direct_value(node, "r")
        merge_keys = [
            p for p in r.value
            if isinstance(p[0], ScalarNode) and p[0].tag == MERGE_TAG
        ]
        self.assertEqual(len(merge_keys), 1)
        self.assertEqual(merge_keys[0][0].value, "<<")
        self.assertIs(merge_keys[0][1], direct_value(node, "d"))
        # The copy still passes acceptance with the same path.
        yaml.safe_load(out, require_redacted=(("d", "k"),))

        # Redacting the receiver's explicit key targets that declaration.
        out2 = yaml.safe_dump(src, redact_paths=(("r", "k"),))
        data2 = yaml.safe_load(out2, require_redacted=(("r", "k"),))
        self.assertEqual(data2["r"]["k"], REDACTED)
        self.assertEqual(data2["d"]["k"], "secret-default")

    def test_merge_list_order_precedence_preserved(self):
        src = (
            "b1: &b1 {k: first, only1: x}\n"
            "b2: &b2 {k: second, only2: y}\n"
            "recv:\n"
            "  <<: [*b1, *b2]\n"
        )
        # Path recv.k resolves to the earlier source b1's declaration.
        out = yaml.safe_dump(src, redact_paths=(("recv", "k"),))
        data = yaml.safe_load(out, require_redacted=(("recv", "k"),))
        self.assertEqual(data["recv"]["k"], REDACTED)
        self.assertEqual(data["b1"]["k"], REDACTED)
        self.assertEqual(data["b2"]["k"], "second")
        self.assertEqual(data["recv"]["only1"], "x")
        self.assertEqual(data["recv"]["only2"], "y")

        # Output keeps the merge list with the same source order.
        node = root_map(out)
        b1 = direct_value(node, "b1")
        b2 = direct_value(node, "b2")
        recv = direct_value(node, "recv")
        merge_pair = [p for p in recv.value
                       if isinstance(p[0], ScalarNode) and p[0].tag == MERGE_TAG][0]
        seq = merge_pair[1]
        self.assertIsInstance(seq, SequenceNode)
        self.assertEqual(len(seq.value), 2)
        self.assertIs(seq.value[0], b1)
        self.assertIs(seq.value[1], b2)
        # Text retains flow merge list and anchor/alias tokens.
        self.assertIn("<<: [*", out)
        self.assertIn(", *id002]", out)

    def test_source_can_inherit(self):
        src = (
            "inner: &inner\n"
            "  pw: deep-secret\n"
            "outer: &outer\n"
            "  <<: *inner\n"
            "mid:\n"
            "  <<: *outer\n"
        )
        out = yaml.safe_dump(src, redact_paths=(("mid", "pw"),))
        data = yaml.safe_load(out, require_redacted=(("mid", "pw"),))
        self.assertEqual(data["inner"]["pw"], REDACTED)
        self.assertEqual(data["outer"]["pw"], REDACTED)
        self.assertEqual(data["mid"]["pw"], REDACTED)
        self.assertEqual(count_marker_tokens(out), 1)

    def test_container_alias_sharing_preserved(self):
        src = (
            "base: &base\n"
            "  pw: secret\n"
            "  n: 1\n"
            "copy: *base\n"
        )
        out = yaml.safe_dump(src, redact_paths=(("base", "pw"),))
        # Node-level sharing/alias preserved (anchors may be renamed).
        node = root_map(out)
        base_node = direct_value(node, "base")
        copy_node = direct_value(node, "copy")
        self.assertIs(base_node, copy_node)
        self.assertEqual(direct_value(base_node, "pw").value, REDACTED)
        self.assertRegex(out, r"base: &id\d+")
        self.assertRegex(out, r"copy: \*id\d+")
        # Ordinary safe load yields the same shared Python container.
        data = yaml.safe_load(out)
        self.assertIs(data["base"], data["copy"])
        self.assertEqual(data["base"]["pw"], REDACTED)
        self.assertEqual(data["copy"]["pw"], REDACTED)
        yaml.safe_load(out, require_redacted=(("base", "pw"),))

    def test_container_cycle_preserved(self):
        src = (
            "node: &n\n"
            "  name: cycle-me\n"
            "  self: *n\n"
        )
        out = yaml.safe_dump(src, redact_paths=(("node", "name"),))
        node = root_map(out)
        n = direct_value(node, "node")
        self.assertIs(direct_value(n, "self"), n)
        self.assertEqual(direct_value(n, "name").value, REDACTED)
        self.assertRegex(out, r"node: &id\d+")
        self.assertRegex(out, r"self: \*id\d+")
        data = yaml.safe_load(out)
        self.assertIs(data["node"]["self"], data["node"])
        self.assertEqual(data["node"]["name"], REDACTED)
        yaml.safe_load(out, require_redacted=(("node", "name"),))

    def test_scalar_alias_shared_other_declaration_kept(self):
        src = "a: &s secret\nb: *s\n"
        # Redact declaration a only.
        out = yaml.safe_dump(src, redact_paths=(("a",),))
        data = yaml.safe_load(out, require_redacted=(("a",),))
        self.assertEqual(data["a"], REDACTED)
        self.assertEqual(data["b"], "secret")  # other declaration untouched
        node = root_map(out)
        self.assertEqual(direct_value(node, "a").value, REDACTED)
        bval = direct_value(node, "b")
        self.assertIsInstance(bval, ScalarNode)
        self.assertEqual(bval.value, "secret")

        # Redact declaration b instead.
        out_b = yaml.safe_dump(src, redact_paths=(("b",),))
        data_b = yaml.safe_load(out_b, require_redacted=(("b",),))
        self.assertEqual(data_b["b"], REDACTED)
        self.assertEqual(data_b["a"], "secret")

        # Redact both declarations -> both markers.
        out_both = yaml.safe_dump(
            src, redact_paths=(("a",), ("b",))
        )
        data_both = yaml.safe_load(
            out_both, require_redacted=(("a",), ("b",))
        )
        self.assertEqual(data_both, {"a": REDACTED, "b": REDACTED})
        self.assertEqual(count_marker_tokens(out_both), 2)

    def test_idempotent_redaction(self):
        src = (
            "defaults: &d\n"
            "  password: secret\n"
            "  timeout: 30\n"
            "prod:\n"
            "  <<: *d\n"
            "servers:\n"
            "  - name: web\n"
            "    key: k1\n"
        )
        paths = (
            ("defaults", "password"),
            ("prod", "password"),
            ("servers", 0, "key"),
        )
        out1 = yaml.safe_dump(src, redact_paths=paths)
        yaml.safe_load(out1, require_redacted=paths)
        out2 = yaml.safe_dump(out1, redact_paths=paths)
        self.assertEqual(out2, out1)  # values/sharing/merges unchanged
        yaml.safe_load(out2, require_redacted=paths)
        out3 = yaml.safe_dump(out2, redact_paths=paths)
        self.assertEqual(out3, out1)

    def test_allowed_scalar_types_preserved(self):
        src = (
            "s: hello\n"
            "quoted_num: '123'\n"
            "i: 42\n"
            "hex: 0x10\n"
            "f: 1.5\n"
            "b: true\n"
            "n: null\n"
            "lst:\n"
            "  - 1\n"
            "  - two\n"
            "mp:\n"
            "  z: 9\n"
            "secret: shh\n"
        )
        out = yaml.safe_dump(src, redact_paths=(("secret",),))
        data = yaml.safe_load(out, require_redacted=(("secret",),))
        self.assertIsInstance(data["s"], str)
        self.assertIsInstance(data["quoted_num"], str)
        self.assertEqual(data["quoted_num"], "123")
        self.assertIsInstance(data["i"], int)
        self.assertEqual(data["i"], 42)
        self.assertEqual(data["hex"], 16)
        self.assertIsInstance(data["f"], float)
        self.assertEqual(data["f"], 1.5)
        self.assertIsInstance(data["b"], bool)
        self.assertTrue(data["b"])
        self.assertIsNone(data["n"])
        self.assertEqual(data["lst"], [1, "two"])
        self.assertEqual(data["mp"], {"z": 9})
        self.assertEqual(data["secret"], REDACTED)

    def test_integer_list_indices_nested(self):
        src = "rows:\n  - id: 1\n    token: t1\n  - id: 2\n    token: t2\n"
        out = yaml.safe_dump(
            src, redact_paths=(("rows", 1, "token"),)
        )
        data = yaml.safe_load(
            out, require_redacted=(("rows", 1, "token"),)
        )
        self.assertEqual(data["rows"][0]["token"], "t1")
        self.assertEqual(data["rows"][1]["token"], REDACTED)
        self.assertEqual(count_marker_tokens(out), 1)

    def test_bytes_source_accepted(self):
        out = yaml.safe_dump(b"a: secret\n", redact_paths=(("a",),))
        self.assertIsInstance(out, str)
        self.assertEqual(
            yaml.safe_load(out, require_redacted=(("a",),)),
            {"a": REDACTED},
        )


# ---------------------------------------------------------------------------
# 6. Recipient verification negatives
# ---------------------------------------------------------------------------

class TestVerificationFailures(unittest.TestCase):
    SRC = "d: &d\n  pw: secret\nr:\n  <<: *d\n"
    PATHS = (("d", "pw"), ("r", "pw"))

    def test_tampered_value_raises_yamlerror(self):
        good = yaml.safe_dump(self.SRC, redact_paths=self.PATHS)
        for bad in (
            good.replace("'" + REDACTED + "'", "leaked-secret"),
            good.replace(REDACTED, "secret"),
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(yaml.YAMLError):
                    yaml.safe_load(bad, require_redacted=self.PATHS)

    def test_unquoted_marker_is_not_string_marker(self):
        good = yaml.safe_dump(self.SRC, redact_paths=self.PATHS)
        bad = good.replace("'" + REDACTED + "'", "[" + REDACTED + "]")
        # '[REDACTED]' unquoted parses as a list -> not the required string.
        with self.assertRaises(yaml.YAMLError):
            yaml.safe_load(bad, require_redacted=self.PATHS)

    def test_wrong_paths_on_redacted_doc(self):
        good = yaml.safe_dump(self.SRC, redact_paths=self.PATHS)
        with self.assertRaises(ValueError):
            yaml.safe_load(good, require_redacted=(("d", "missing"),))

    def test_verify_returns_data_with_merges_expanded(self):
        good = yaml.safe_dump(self.SRC, redact_paths=self.PATHS)
        data = yaml.safe_load(good, require_redacted=self.PATHS)
        self.assertEqual(data["r"]["pw"], REDACTED)
        self.assertEqual(data, yaml.safe_load(good))


# ---------------------------------------------------------------------------
# 7. Delivered sender/receiver demo end to end
# ---------------------------------------------------------------------------

class TestDeliveredDemo(unittest.TestCase):
    DEMO = os.path.join(WORKSPACE, "demo")
    SENDER = os.path.join(DEMO, "sender.py")
    RECEIVER = os.path.join(DEMO, "receiver.py")
    REDACTED = os.path.join(DEMO, "config.redacted.yaml")
    COPY = os.path.join(DEMO, "config.copy.yaml")

    def run_script(self, path):
        env = dict(os.environ)
        proc = subprocess.run(
            [sys.executable, path],
            cwd=WORKSPACE,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=120,
        )
        self.assertEqual(
            proc.returncode, 0,
            "script %s failed:\n%s" % (path, proc.stdout),
        )
        return proc.stdout

    def test_sender_then_receiver(self):
        out_sender = self.run_script(self.SENDER)
        self.assertIn("config.redacted.yaml", out_sender)
        self.assertTrue(os.path.exists(self.REDACTED))
        redacted_text = open(self.REDACTED, encoding="utf-8").read()
        # The shipped artifact itself must pass acceptance with shared paths.
        sys.path.insert(0, self.DEMO)
        import redaction_paths  # noqa: E402
        data = yaml.safe_load(
            redacted_text, require_redacted=redaction_paths.PATHS
        )
        self.assertEqual(data["admin_token"], REDACTED)
        self.assertEqual(
            data["staging"]["database"]["password"], REDACTED
        )
        self.assertEqual(data["backup_contact"], "ops@example.com")

        out_receiver = self.run_script(self.RECEIVER)
        self.assertIn("验收通过", out_receiver)
        self.assertIn("timeout_seconds -> defaults=60", out_receiver)
        self.assertTrue(os.path.exists(self.COPY))
        copy_data = yaml.safe_load(open(self.COPY, encoding="utf-8"))
        self.assertEqual(copy_data["defaults"]["timeout_seconds"], 60)
        self.assertEqual(copy_data["staging"]["timeout_seconds"], 60)
        self.assertEqual(copy_data["production"]["timeout_seconds"], 60)
        # The original redacted artifact is untouched by the copy tweak.
        original = yaml.safe_load(
            open(self.REDACTED, encoding="utf-8"),
            require_redacted=redaction_paths.PATHS,
        )
        self.assertEqual(
            original["defaults"]["timeout_seconds"], 30
        )


class TestCli(unittest.TestCase):
    CLI = os.path.join(WORKSPACE, "redact_yaml.py")

    def run_cli(self, *args, expect_code=0):
        proc = subprocess.run(
            [sys.executable, self.CLI, *args],
            cwd=WORKSPACE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=60,
        )
        self.assertEqual(
            proc.returncode, expect_code,
            "cli %r failed (%d):\nstdout:%s\nstderr:%s"
            % (args, proc.returncode, proc.stdout, proc.stderr),
        )
        return proc

    def test_cli_redact_and_verify_roundtrip(self):
        src = os.path.join(WORKSPACE, "demo", "config.yaml")
        out_file = os.path.join(WORKSPACE, "demo", "cli_test_redacted.yaml")
        try:
            proc = self.run_cli(
                "redact", src,
                "--path", '("admin_token",)',
                "--path", '("database_defaults", "password")',
                "--path", '("servers", 0, "ssh", "private_key")',
                "-o", out_file,
            )
            self.assertIn("redacted 3 path(s)", proc.stdout)
            text = open(out_file, encoding="utf-8").read()
            self.assertIn("admin_token: '[REDACTED]'", text)
            self.assertIn("password: '[REDACTED]'", text)
            # server-1 key was not targeted and keeps its value.
            self.assertIn('private_key: "fake-private-key-web-2"', text)

            ok = self.run_cli(
                "verify", out_file,
                "--path", '("admin_token",)',
                "--path", '("database_defaults", "password")',
                "--path", '("servers", 0, "ssh", "private_key")',
            )
            self.assertIn("OK: all 3 path(s) are '[REDACTED]'", ok.stdout)

            bad = self.run_cli(
                "verify", out_file,
                "--path", '("admin_token",)',
                "--path", '("missing",)',
                expect_code=1,
            )
            self.assertIn("ValueError", bad.stderr)

            bad_paths = self.run_cli(
                "redact", src,
                "--path", '("admin_token", True)',
                "-o", os.path.join(WORKSPACE, "demo", "should_not_exist.yaml"),
                expect_code=1,
            )
            self.assertIn("ValueError", bad_paths.stderr)
            self.assertFalse(
                os.path.exists(
                    os.path.join(WORKSPACE, "demo", "should_not_exist.yaml")
                )
            )
        finally:
            for path in (
                out_file,
                os.path.join(WORKSPACE, "demo", "cli_test_redacted.yaml"),
                os.path.join(WORKSPACE, "demo", "should_not_exist.yaml"),
            ):
                if os.path.exists(path):
                    os.remove(path)


if __name__ == "__main__":
    unittest.main(verbosity=2)
