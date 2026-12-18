import json

from hbdsp.cli import main
from hbdsp.fake import FakeBus


def run(capsys, bus, *argv):
    rc = main(list(argv), smbus=bus)
    out, err = capsys.readouterr()
    return rc, out, err


def test_set_and_show(capsys, fake8):
    rc, _, err = run(capsys, fake8, "set", "3", "pre", "2", "peq", "6500", "--q", "2", "--gain", "-3")
    assert rc == 0, err
    rc, out, _ = run(capsys, fake8, "show", "3")
    assert rc == 0 and "PEQ" in out and "6500" in out


def test_refused_exit_2(capsys, fake8):
    n = 0
    for path in ("pre", "post"):
        for ch in range(8):
            for st in range(20):
                if n < 160:
                    assert run(capsys, fake8, "set", str(ch), path, str(st), "peq", "1000")[0] == 0
                    n += 1
    rc, out, err = run(capsys, fake8, "set", "7", "post", "19", "peq", "1000")
    assert rc == 2 and "pool full" in err


def test_range_refused_exit_2(capsys, fake8):
    rc, _, err = run(capsys, fake8, "set", "0", "pre", "0", "peq", "30000")
    assert rc == 2 and "out of range" in err


def test_json_status(capsys, fake8):
    rc, out, _ = run(capsys, fake8, "--json", "status")
    d = json.loads(out)
    assert rc == 0 and "rate" in d and "load_pct" in d


def test_mix_on_off(capsys, fake8):
    assert run(capsys, fake8, "mix", "4", "0", "on")[0] == 0
    assert fake8.mix[4][0] == 1.0
    assert run(capsys, fake8, "mix", "4", "0", "off")[0] == 0
    assert fake8.mix[4][0] == 0.0
    rc, out, _ = run(capsys, fake8, "matrix")
    assert rc == 0 and out.count("\n") >= 9


def test_mix_gain_on_legacy(capsys, fake2):
    assert run(capsys, fake2, "mix", "0", "1", "0.5")[0] == 0
    assert fake2.mix[0][1] == 0.5


def test_response_table(capsys, fake8):
    run(capsys, fake8, "set", "3", "post", "0", "peq", "1000", "--q", "1", "--gain", "6")
    rc, out, _ = run(capsys, fake8, "response", "3")
    rows = [l for l in out.splitlines() if l.strip() and l.split()[0].replace(".", "").isdigit()]
    assert rc == 0 and len(rows) == 31
    row = [l for l in rows if float(l.split()[0]) == 1000][0]
    assert abs(float(row.split()[1]) - 6.0) < 0.1


def test_response_svg(capsys, fake8, tmp_path):
    f = tmp_path / "out.svg"
    run(capsys, fake8, "set", "3", "post", "0", "peq", "1000", "--q", "1", "--gain", "6")
    rc, _, _ = run(capsys, fake8, "response", "3", "--phase", "--svg", str(f))
    assert rc == 0 and f.read_text().startswith("<svg")


def test_lr_alias(capsys, fake8):
    run(capsys, fake8, "set", "0", "pre", "0", "hpf", "40")
    assert run(capsys, fake8, "show", "L")[1] == run(capsys, fake8, "show", "0")[1]


def test_io_error_exit_1(capsys, fake8):
    fake8.fail_next(100)
    rc, _, err = run(capsys, fake8, "status")
    assert rc == 1 and err


def test_files_and_presets(capsys, fake8, tmp_path):
    f = tmp_path / "s.json"
    run(capsys, fake8, "name", "4", "Sub")
    run(capsys, fake8, "set", "4", "post", "0", "lpf", "80")
    assert run(capsys, fake8, "export", str(f))[0] == 0
    assert run(capsys, fake8, "reset")[0] == 0
    assert run(capsys, fake8, "import", str(f))[0] == 0
    assert "LPF" in run(capsys, fake8, "show", "4")[1]
    assert run(capsys, fake8, "preset", "save", "1")[0] == 0
    assert "1" in run(capsys, fake8, "preset", "list")[1]


def test_response_follows_routing(capsys, fake8):
    # out 4 takes in 0 and in 1; in 0 has a -6 dB PEQ at 1 kHz in pre,
    # out 4 has +3 dB at 1 kHz in post; ch 4's own pre filter is not in the path
    run(capsys, fake8, "set", "0", "pre", "0", "peq", "1000", "--q", "1", "--gain", "-6")
    run(capsys, fake8, "set", "4", "pre", "0", "peq", "1000", "--q", "1", "--gain", "-20")
    run(capsys, fake8, "set", "4", "post", "0", "peq", "1000", "--q", "1", "--gain", "3")
    for a in (("4", "0", "on"), ("4", "1", "on"), ("4", "4", "off")):
        run(capsys, fake8, "mix", *a)
    rc, out, _ = run(capsys, fake8, "response", "4")
    assert rc == 0 and "in 0" in out and "in 1" in out
    row = [l for l in out.splitlines() if l.split() and l.split()[0] == "1000"][0].split()
    assert abs(float(row[1]) + 3.0) < 0.1 and abs(float(row[2]) - 3.0) < 0.1


def test_response_unrouted_output(capsys, fake8):
    run(capsys, fake8, "mix", "6", "6", "off")
    rc, out, _ = run(capsys, fake8, "response", "6")
    assert rc == 0 and "no input" in out


def test_status_explains_bypass(capsys, fake8):
    out = run(capsys, fake8, "status")[1]
    assert "bypass" in out and "no effect" in out
    run(capsys, fake8, "bypass", "off")
    assert "no effect" not in run(capsys, fake8, "status")[1]


def test_status_without_stream(capsys, fake8):
    fake8.rate = 0
    out = run(capsys, fake8, "status")[1]
    assert "no stream" in out and "0 kHz" not in out


def test_show_says_when_legacy_values_are_unknown(capsys, fake2):
    fake2.presets[2] = fake2._snapshot()
    assert run(capsys, fake2, "preset", "load", "2")[0] == 0
    assert "unknown" in run(capsys, fake2, "show", "0")[1]


def test_routing_list_and_apply(capsys, fake8):
    rc, out, _ = run(capsys, fake8, "routing")
    assert rc == 0 and "stereo-2way" in out and "2.1" in out and "biquads" in out
    assert run(capsys, fake8, "routing", "stereo-2way")[0] == 0
    assert fake8.mix[2][0] == 1.0 and fake8.mix[2][2] == 0.0


def test_routing_too_few_channels(capsys, fake2):
    rc, _, err = run(capsys, fake2, "routing", "2.1")
    assert rc == 2 and "3 channels" in err
