import unittest

from scripts.normalize_selinux_seqno import NormalizationError, normalize_text


SOURCE = """\
static ssize_t sel_write_access(void);
static ssize_t susfs_sel_write_access(void);

static ssize_t sel_write_access(void)
{
\tsecurity_compute_av_user();
}

static ssize_t susfs_sel_write_access(void)
{
\tsusfs_security_compute_av_user();
}
"""


class NormalizeSelinuxSeqnoTests(unittest.TestCase):
    def test_inserts_both_normalizations(self):
        normalized, changed = normalize_text(SOURCE)

        self.assertEqual(changed, 2)
        self.assertIn("avd.seqno = policyload;", normalized)
        self.assertIn("avd.seqno = 1;", normalized)

    def test_existing_normalizations_are_idempotent(self):
        normalized, _ = normalize_text(SOURCE)

        unchanged, changed = normalize_text(normalized)

        self.assertEqual(changed, 0)
        self.assertEqual(unchanged, normalized)

    def test_missing_anchor_fails(self):
        source = SOURCE.replace("\tsecurity_compute_av_user();", "\tother_call();")

        with self.assertRaisesRegex(NormalizationError, "expected exactly one occurrence"):
            normalize_text(source)

    def test_duplicate_anchor_fails(self):
        source = SOURCE.replace(
            "\tsecurity_compute_av_user();",
            "\tsecurity_compute_av_user();\n\tsecurity_compute_av_user();",
        )

        with self.assertRaisesRegex(NormalizationError, "expected exactly one occurrence"):
            normalize_text(source)

    def test_partial_normalization_fails(self):
        source = SOURCE.replace(
            "\tsecurity_compute_av_user();",
            "\tsecurity_compute_av_user();\n\tavd.seqno = policyload;",
        )

        with self.assertRaisesRegex(NormalizationError, "partial seqno normalization"):
            normalize_text(source)


if __name__ == "__main__":
    unittest.main()
