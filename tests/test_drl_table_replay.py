"""仅用合成的静态配刀输入核验内存复算。"""

import unittest

from scripts.drl_hook_check import check_table
from scripts.drl_hook_input import parse_hook_input
from scripts.drl_table_replay import replay_table


def _sample(*sizes):
    count = len(sizes)
    return {
        "ncMACHINE": ("lt_excellon",), "ncLAYER": ("sample_",), "ncSET": ("sample_",),
        "ncTHICKNESS": ("0",), "ncSIZE": sizes, "ncCOUNT": ("1",) * count,
        "ncSHAPE": ("hole",) * count, "ncTYPE": ("PLATE",) * count,
        "ncTOUCH_COPPER": ("no",) * count, "ncFLAG": ("0",) * count,
        "ncPLUS_TOL": ("0",) * count, "ncMINUS_TOL": ("0",) * count,
        "ncDESIGNATOR": ("",) * count,
    }


class TableReplayTests(unittest.TestCase):
    def test_static_rows_keep_input_order_duplicate_sizes_and_exact_line_endings(self):
        data = parse_hook_input("""
set ncMACHINE=(lt_excellon)
set ncLAYER=(sample_)
set ncSET=(sample_)
set ncTHICKNESS=(0)
set ncSIZE=(1010 2010 201 1010 70)
set ncCOUNT=(2 10 1 3 4)
set ncSHAPE=(hole hole slot slot hole)
set ncTYPE=(PLATE PLATE PLATE PLATE PLATE)
set ncTOUCH_COPPER=(no no no no no)
set ncFLAG=(0 0 0 0 0)
set ncPLUS_TOL=(0 0 0 0 0)
set ncMINUS_TOL=(0 0 0 0 0)
set ncDESIGNATOR=("" "" "" "" "")
""")
        original = data.copy()
        actual = replay_table(data, ["1.010", "2.01", ".201", "1.0100", "0.070"])
        self.assertIsInstance(actual, bytes)
        self.assertEqual(actual, (
            b"1 1010 n regular 300 85 machine 1 sep 500 1 1010 4 4 400 \r\n"
            b"2 2010 n regular 300 85 machine 1 sep 500 2 2010 2 2 400 \r\n"
            b"3 201 n regular 300 85 machine 1 sep 500 3 201 1 1 400 \r\n"
            b"4 1010 n regular 300 85 machine 1 sep 500 4 1010 4 4 400 \r\n"
            b"5 70 n regular 300 85 machine 1 sep 500 5 70 3 3 400 \r\n"
        ))
        self.assertEqual(data, original)

    def test_special_sizes_only_take_ranks_when_present(self):
        for sizes, mm, ranks in (
            (("200", "2010", "2010"), (".2", "2.010", "2.01"), (2, 1, 1)),
            (("100", "201", "200"), (".1", ".201", ".2"), (2, 1, 3)),
            (("2000", "200", "90"), ("2", ".2", ".09"), (3, 2, 1)),
            (("250",), (".25",), (1,)),
        ):
            with self.subTest(sizes=sizes):
                rows = replay_table(_sample(*sizes), mm).decode("ascii").splitlines()
                self.assertEqual([line.split()[12:14] for line in rows], [[str(n)] * 2 for n in ranks])

    def test_nibble_keeps_original_size_and_group_distinct_from_returned_bit(self):
        data = dict(_sample("6001", "3200", "6000", "7700", "6001"),
                    ncSHAPE=("hole", "hole", "slot", "hole", "slot"))
        mm = ("6.001", "3.2", "6", "7.7", "6.001")
        observed = (
            b"1 3200 n nibble 300 85 machine 1 sep 500 1 6001 3 3 400 \r\n"
            b"2 3200 n regular 300 85 machine 1 sep 500 2 3200 1 1 400 \r\n"
            b"3 6000 n regular 300 85 machine 1 sep 500 3 6000 2 2 400 \r\n"
            b"4 3200 n nibble 300 85 machine 1 sep 500 4 7700 4 4 400 \r\n"
            b"5 3200 n nibble 300 85 machine 1 sep 500 5 6001 3 3 400 \r\n"
        )
        self.assertEqual(replay_table(data, mm), observed)
        report = check_table(data, observed.decode("ascii"), mm)
        self.assertEqual(sum("nibble" in issue for issue in report.issues), 3)
        self.assertNotIn("同组不同", str(report.issues))
        with self.assertRaisesRegex(ValueError, "30000"):
            replay_table(_sample("30001"), ["30.001"])

    def test_rejects_machine_or_set_outside_controlled_scope(self):
        for name, values in (("ncMACHINE", ("LT_EXCELLON",)), ("ncMACHINE", ("xytd_excellon_proto",)),
                             ("ncLAYER", ("",)), ("ncSET", (" ",)), ("ncSET", ("other",)),
                             ("ncTHICKNESS", ("1",)), ("ncTHICKNESS", ("0", "0")),
                             ("ncUNKNOWN", ("0",))):
            with self.subTest(name=name, values=values), self.assertRaisesRegex(ValueError, name):
                replay_table(dict(_sample("250"), **{name: values}), (".250",))

    def test_required_arrays_must_be_present_nonempty_and_aligned(self):
        sample = _sample("100", "200")
        for name in sample:
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                partial = sample.copy()
                del partial[name]
                replay_table(partial, (".1", ".2"))
            if len(sample[name]) == 2 and name != "ncSIZE":
                with self.subTest(short=name), self.assertRaisesRegex(ValueError, name):
                    replay_table(dict(sample, **{name: sample[name][:1]}), (".1", ".2"))
        with self.assertRaisesRegex(ValueError, "ncSIZE"):
            replay_table(_sample(), ())

    def test_rejects_unsupported_values_in_later_rows(self):
        for name, value in (("ncSHAPE", "SLOT"), ("ncTYPE", "NON_PLATE"), ("ncTOUCH_COPPER", "yes"),
                            ("ncFLAG", "1"), ("ncPLUS_TOL", "1"), ("ncMINUS_TOL", "-1"),
                            ("ncDESIGNATOR", " "), ("ncCOUNT", "0"), ("ncCOUNT", "-1"),
                            ("ncCOUNT", "1.0"), ("ncCOUNT", "１")):
            sample = _sample("250", "250")
            sample[name] = (sample[name][0], value)
            with self.subTest(name=name, value=value), self.assertRaisesRegex(ValueError, f"原行 2.*{name}"):
                replay_table(sample, (".25", ".25"))

    def test_size_must_be_a_positive_ascii_integer_in_micrometres(self):
        for invalid in ("", "0", "0201", "-201", "+201", "２０１", "201 ", "201.0", ".201", "2.01e2"):
            with self.subTest(size=invalid), self.assertRaisesRegex(ValueError, "原行 1.*ncSIZE"):
                replay_table(_sample(invalid), (".201",))

    def test_independent_reference_must_be_exact_in_original_row_order(self):
        for mm in (None, (), (".254",), (".254", ".200", ".200"), (".200", ".254"),
                   (".254", ".20000000001"), (".254", "200"), (".254", "NaN"), (".254", 0.2)):
            with self.subTest(mm=mm), self.assertRaisesRegex(ValueError, "独立刀径"):
                replay_table(_sample("254", "200"), mm)
        with self.assertRaisesRegex(ValueError, "原行 2.*独立刀径"):
            replay_table(_sample("254", "10"), (".254", ".254"))
