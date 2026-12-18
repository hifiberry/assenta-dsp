import pytest

from hbdsp.device import Device, Filter
from hbdsp.fake import FakeBus
from hbdsp.tui.app import HbdspApp

SIZE = (180, 60)


def app_for(fake):
    return HbdspApp(Device.open(bus=1, smbus=fake))


async def add_filter(app, pilot, ftype, freq, q, gain):
    await pilot.press("a")
    await pilot.pause()
    dlg = app.screen
    dlg.query_one("#type").value = ftype
    dlg.query_one("#freq").value = str(freq)
    dlg.query_one("#q").value = str(q)
    dlg.query_one("#gain").value = str(gain)
    await pilot.click("#ok")
    await pilot.pause()
    return dlg


@pytest.mark.parametrize("model,n", [("dac8xhd", 8), ("assenta", 2)])
async def test_starts_and_lists_channels(state_dir, model, n):
    app = app_for(FakeBus(model))
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        assert len(app.query_one("#channels").children) == n


async def test_add_filter_updates_plot_and_board(fake8):
    app = app_for(fake8)
    async with app.run_test(size=SIZE) as pilot:
        app.select_channel(3)
        await pilot.pause()
        await add_filter(app, pilot, "PEQ", 1000, 1, 6)
        assert app.screen is app.screen_stack[0]                 # dialog closed
        assert fake8.pre[3][0].type == 3 and fake8.pre[3][0].gain == 6
        mags = app.plot_data[0][2]
        assert abs(max(mags) - 6.0) < 0.2


async def test_refused_keeps_dialog(fake8):
    dev = Device.open(bus=1, smbus=fake8)
    k = 0
    for ch in range(8):
        for path in ("pre", "post"):
            for st in range(20):
                if k < 160 and ch != 3:
                    dev.set_filter(ch, path, st, Filter("PEQ", 1000, 1, 1))
                    k += 1
    for st in range(20):
        if k < 160:
            dev.set_filter(3, "post", st, Filter("PEQ", 1000, 1, 1))
            k += 1
    app = HbdspApp(dev)
    async with app.run_test(size=SIZE) as pilot:
        app.select_channel(3)
        await pilot.pause()
        dlg = await add_filter(app, pilot, "PEQ", 2000, 1, 3)
        assert app.screen is dlg
        assert "pool full" in str(dlg.query_one("#error").render())
        assert fake8.pre[3][0].type == 0


async def test_undo(fake8):
    Device.open(bus=1, smbus=fake8).set_filter(2, "pre", 0, Filter("LPF", 5000, 0.7, 0))
    app = app_for(fake8)
    async with app.run_test(size=SIZE) as pilot:
        app.select_channel(2)
        await pilot.pause()
        app.query_one("#pre").focus()
        await pilot.press("e")
        await pilot.pause()
        app.screen.query_one("#freq").value = "300"
        await pilot.click("#ok")
        await pilot.pause()
        assert abs(fake8.pre[2][0].freq - 300) < 1e-3
        await pilot.press("u")
        await pilot.pause()
        assert abs(fake8.pre[2][0].freq - 5000) < 1e-3


async def test_delete_and_undo(fake8):
    Device.open(bus=1, smbus=fake8).set_filter(2, "post", 0, Filter("HPF", 40, 0.7, 0))
    app = app_for(fake8)
    async with app.run_test(size=SIZE) as pilot:
        app.select_channel(2)
        await pilot.pause()
        app.query_one("#post").focus()
        await pilot.press("d")
        await pilot.pause()
        assert fake8.post[2][0].type == 0
        await pilot.press("u")
        await pilot.pause()
        assert fake8.post[2][0].type == 1


async def test_matrix_edit(fake8):
    app = app_for(fake8)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("x")
        await pilot.pause()
        await pilot.click("#m-4-0")
        await pilot.click("#ok")
        await pilot.pause()
        assert fake8.mix[4][0] == 1.0
        assert app.screen is app.screen_stack[0]


async def test_reload_shows_external_change(fake8):
    app = app_for(fake8)
    async with app.run_test(size=SIZE) as pilot:
        app.select_channel(1)
        await pilot.pause()
        Device.open(bus=1, smbus=fake8).set_filter(1, "post", 4, Filter("NCH", 777, 5, 0))
        await pilot.press("R")
        await pilot.pause()
        assert "777" in app.chain_text()


async def test_status_line_survives_io_error(fake8):
    app = app_for(fake8)
    async with app.run_test(size=SIZE) as pilot:
        fake8.fail_next(100)
        app.refresh_status()
        await pilot.pause()
        assert "I/O error" in str(app.query_one("#status").render())


async def test_routed_output_shows_one_curve_per_input(fake8):
    d = Device.open(bus=1, smbus=fake8)
    d.set_mix(4, 0, 1.0)
    d.set_mix(4, 1, 1.0)
    app = HbdspApp(d)
    async with app.run_test(size=SIZE) as pilot:
        app.select_channel(4)
        await pilot.pause()
        assert [p[0] for p in app.plot_data] == ["in 0 -> 4", "in 1 -> 4", "in 4 -> 4"]
        text = str(app.query_one("#levels").render())
        assert "in 0 -> 4" in text and "from in 0, 1, 4" in text


async def test_failed_undo_is_not_reported_and_kept(fake8):
    d = Device.open(bus=1, smbus=fake8)
    d.set_filter(0, "pre", 0, Filter("HPF", 40, 0.7, 0))
    app = HbdspApp(d)
    async with app.run_test(size=SIZE) as pilot:
        app.query_one("#pre").focus()
        await pilot.press("d")
        await pilot.pause()
        other = Device.open(bus=1, smbus=fake8)
        k = 0
        for ch in range(1, 8):
            for path in ("pre", "post"):
                for st in range(20):
                    if k < 160:
                        other.set_filter(ch, path, st, Filter("PEQ", 1000, 1, 1))
                        k += 1
        await pilot.press("u")
        await pilot.pause()
        msgs = [n.message for n in app._notifications]
        assert not any(m.startswith("undone") for m in msgs) and any("pool full" in m for m in msgs)
        assert app.undo is not None
        other.clear_filter(1, "pre", 0)
        await pilot.press("u")
        await pilot.pause()
        assert fake8.pre[0][0].type == 1


async def test_matrix_dialog_keeps_fractional_gains(fake2):
    d = Device.open(bus=1, smbus=fake2)
    d.set_mix(0, 1, 0.5)
    app = HbdspApp(d)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("x")
        await pilot.pause()
        await pilot.click("#m-1-0")
        await pilot.click("#ok")
        await pilot.pause()
        assert fake2.mix[1][0] == 1.0 and fake2.mix[0][1] == 0.5


@pytest.mark.parametrize("vin,vout", [("-6", "-90"), ("-6", "nan")])
async def test_levels_dialog_checks_everything_first(fake8, vin, vout):
    app = app_for(fake8)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("v")
        await pilot.pause()
        dlg = app.screen
        dlg.query_one("#vin").value = vin
        dlg.query_one("#vout").value = vout
        await pilot.click("#ok")
        await pilot.pause()
        assert app.screen is dlg and str(dlg.query_one("#error").render())
        assert fake8.vol_in[0] == 1.0


async def test_matrix_dialog_preset(fake8):
    app = app_for(fake8)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("x")
        await pilot.pause()
        app.screen.query_one("#preset").value = "stereo-2way"
        await pilot.pause()
        await pilot.click("#ok")
        await pilot.pause()
        from hbdsp import routings
        assert fake8.mix == routings.build("stereo-2way", 8)
