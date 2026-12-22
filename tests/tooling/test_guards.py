from scripts.check import errors, summary


def test_reject_secrets_and_broken_links(tmp_path):
    files = [".env", "test.key", ".env.example", "README.md"]
    for name in files:
        (tmp_path / name).write_text("[missing](missing.md) [valid](.env.example)")
    assert len(list(errors(tmp_path, files))) == 3


def test_report_distinguishes_errors_and_skips(tmp_path):
    xml = tmp_path / "junit.xml"
    xml.write_text('<testsuite><testcase/><testcase><skipped/></testcase><testcase><error/></testcase><testcase><failure/></testcase></testsuite>')
    assert "| 1 | 1 | 2 |" in summary(xml, tmp_path / "coverage", tmp_path / "load")
