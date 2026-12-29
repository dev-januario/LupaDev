#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Lupa — amplia uma região da tela, AO VIVO, em tela cheia.

Fluxo:
  1. Um seletor de tela pergunta QUAL monitor você quer ampliar.
  2. Aparece uma cortina (a própria tela escurecida, mas visível) e você
     arrasta o mouse marcando a área desejada.
  3. Ao soltar, a área escolhida ocupa a tela cheia, AO VIVO.
  4. Esc (ou clique) fecha.

Como rodar:
    ./lupa.sh                                # recomendado (acha o Python certo)
    python3 lupa.py                          # seletor de tela + seleção
    python3 lupa.py --monitor 1              # pula o seletor, usa o monitor 1
    python3 lupa.py --autoregion 0,0,600,400 # abre direto numa região fixa
    python3 lupa.py --selftest               # testa o motor de captura

Observação importante: este script precisa de PyGObject/GTK3. Nesta máquina o
interpretador é o Python 3.12 (`python3`), que já tem o GTK3. Use `./lupa.sh`
ou `python3 lupa.py`.
"""
import argparse
import os
import re
import subprocess
import sys

# Typelibs instalados no nível do usuário (sem sudo) precisam entrar no
# GI_TYPELIB_PATH ANTES de o PyGObject resolver os namespaces.
_USER_GIR = os.path.expanduser("~/.local/share/gir-1.0")
if os.path.isdir(_USER_GIR):
    _cur = os.environ.get("GI_TYPELIB_PATH", "")
    if _USER_GIR not in _cur.split(os.pathsep):
        os.environ["GI_TYPELIB_PATH"] = (
            _USER_GIR + (os.pathsep + _cur if _cur else "")
        )

try:
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    gi.require_version("GdkX11", "3.0")
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import Gdk, GdkPixbuf, GdkX11, GLib, Gtk
except Exception as exc:  # pragma: no cover - depende do ambiente
    sys.stderr.write(
        "Não consegui carregar o GTK3 (PyGObject): %s\n"
        "Dica: rode com o Python que tem o PyGObject, ex.: python3 lupa.py\n" % exc
    )
    raise SystemExit(2)

try:
    from Xlib import X, display as _xdisplay
    from Xlib.XK import string_to_keysym as _keysym
except Exception:  # pragma: no cover - opcional (usado só p/ capturar o Esc)
    X = None
    _xdisplay = None
    _keysym = None

if Gdk.Display.get_default() is None:
    sys.stderr.write(
        "Nenhum display X11 encontrado (DISPLAY=%r).\n"
        "Esta lupa precisa de uma sessão gráfica X11.\n" % os.environ.get("DISPLAY")
    )
    raise SystemExit(2)


# --------------------------------------------------------------------------
# Utilitários de janela (X11) — para achar a janela que está sob a seleção e
# capturá-la DIRETO, evitando o "efeito espelho" (a lupa aparecer dentro dela).
# --------------------------------------------------------------------------

def _cmd(args):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=2).stdout
    except Exception:
        return ""


def _stacking_order():
    """Janelas gerenciadas, da mais baixa para a mais alta (ordem de empilhamento)."""
    out = _cmd(["xprop", "-root", "_NET_CLIENT_LIST_STACKING"])
    return [int(h, 16) for h in re.findall(r"0x[0-9a-fA-F]+", out)]


def _window_geom(xid):
    out = _cmd(["xwininfo", "-id", str(xid)])
    vals = {}
    for line in out.splitlines():
        line = line.strip()
        for key, short in (("Absolute upper-left X", "x"),
                           ("Absolute upper-left Y", "y"),
                           ("Width", "w"),
                           ("Height", "h")):
            if line.startswith(key + ":"):
                try:
                    vals[short] = int(line.split(":", 1)[1])
                except ValueError:
                    pass
    if len(vals) == 4:
        return (vals["x"], vals["y"], vals["w"], vals["h"])
    return None


def _window_type(xid):
    return _cmd(["xprop", "-id", str(xid), "_NET_WM_WINDOW_TYPE"])


def window_at(px, py, exclude=(), include_desktop=False):
    """Janela top-level mais acima que contém o ponto (px, py) em coords de tela.

    Ignora a nossa própria sobreposição (`exclude`), docks/barras (DOCK) e, por
    padrão, o papel de parede (DESKTOP). Com `include_desktop=True`, aceita o
    papel de parede como último recurso (para nunca ficar preto).
    Retorna (xid, (x, y, w, h)) ou (None, None).
    """
    for xid in reversed(_stacking_order()):
        if xid in exclude:
            continue
        wtype = _window_type(xid)
        if "DOCK" in wtype:
            continue
        if not include_desktop and "DESKTOP" in wtype:
            continue
        geom = _window_geom(xid)
        if not geom:
            continue
        x, y, w, h = geom
        if x <= px < x + w and y <= py < y + h:
            return xid, geom
    return None, None


def _foreign_window(xid):
    try:
        return GdkX11.X11Window.foreign_new_for_display(Gdk.Display.get_default(), xid)
    except Exception:
        return None


class WindowCapture:
    """Captura uma região a partir de uma janela X11 específica (cache do handle)."""

    def __init__(self):
        self._xid = None
        self._gw = None

    def grab(self, xid, lx, ly, w, h):
        if w <= 0 or h <= 0:
            return None
        if xid != self._xid:
            self._gw = _foreign_window(xid)
            self._xid = xid
        if self._gw is None:
            return None
        try:
            return Gdk.pixbuf_get_from_window(self._gw, int(lx), int(ly), int(w), int(h))
        except Exception:
            return None


# --------------------------------------------------------------------------
# Monitor / tela
# --------------------------------------------------------------------------

class Monitor:
    def __init__(self, index, geom, primary=False):
        self.index = index
        self.x, self.y, self.w, self.h = geom
        self.primary = primary

    @property
    def rect(self):
        return (self.x, self.y, self.w, self.h)

    def label(self):
        nome = "principal" if self.primary else "auxiliar"
        return "Tela %d — %d×%d (%s)" % (self.index + 1, self.w, self.h, nome)


def _display():
    return Gdk.Display.get_default()


def _screen():
    return _display().get_default_screen()


def monitors():
    disp = _display()
    out = []
    for i in range(disp.get_n_monitors()):
        mon = disp.get_monitor(i)
        g = mon.get_geometry()
        out.append(Monitor(i, (g.x, g.y, g.width, g.height), mon.is_primary()))
    return out


def pointer_position():
    """Posição global do ponteiro (x, y) ou None."""
    try:
        disp = _display()
        seat = disp.get_default_seat()
        dev = seat.get_pointer()
        _screen_obj, x, y = dev.get_position()
        return int(x), int(y)
    except Exception:
        out = _cmd(["xdotool", "getmouselocation", "--shell"])
        m = re.search(r"X=(\d+)\s+Y=(\d+)", out)
        if m:
            return int(m.group(1)), int(m.group(2))
        return None


def monitor_under_point(px, py):
    mons = monitors()
    for mon in mons:
        if mon.x <= px < mon.x + mon.w and mon.y <= py < mon.y + mon.h:
            return mon
    return mons[0]


class EscapeGrab:
    """Captura SOMENTE a tecla Esc (XGrabKey), sem travar o resto do teclado.

    Diferente de um grab global de teclado, isto deixa você digitar normalmente
    em outras janelas (ex.: fazer anotações na outra tela) enquanto a lupa está
    ativa — e ainda assim o Esc é detectado para fechar.
    """

    def __init__(self):
        self._xd = None
        self._root = None
        self._keycode = None
        self._active = False
        self._poll_id = None
        self.on_escape = None
        self._init()

    def _init(self):
        if _xdisplay is None or X is None:
            return
        try:
            self._xd = _xdisplay.Display()
            self._root = self._xd.screen().root
            self._keycode = self._xd.keysym_to_keycode(_keysym("Escape"))
        except Exception:
            self._xd = None

    def grab(self, on_escape):
        """Ativa a captura do Esc. `on_escape` é chamado quando o Esc é apertado."""
        self.on_escape = on_escape
        if self._xd is None:
            return False
        try:
            # AnyModifier garante que o Esc seja pego com/ sem modificadores
            self._root.grab_key(self._keycode, X.AnyModifier, True,
                                X.GrabModeAsync, X.GrabModeAsync)
            self._xd.sync()
            self._active = True
            if self._poll_id is None:
                self._poll_id = GLib.timeout_add(25, self._poll)
            return True
        except Exception:
            return False

    def release(self):
        if self._poll_id is not None:
            GLib.source_remove(self._poll_id)
            self._poll_id = None
        if self._xd is not None and self._active:
            try:
                self._root.ungrab_key(self._keycode, X.AnyModifier)
                self._xd.sync()
            except Exception:
                pass
        self._active = False

    def _poll(self):
        if self._xd is None:
            return False
        try:
            while self._xd.pending_events():
                ev = self._xd.next_event()
                if ev.type == X.KeyPress:
                    if callable(self.on_escape):
                        self.on_escape()
                    return False   # a ação de fechar já removeu este poll
        except Exception:
            pass
        return True


# instância única de captura do Esc (compartilhada entre seletor e zoom)
_ESCAPE = EscapeGrab()


def grab_escape(on_escape):
    """Captura apenas a tecla Esc; retorna True se conseguiu."""
    return _ESCAPE.grab(on_escape)


def release_escape():
    _ESCAPE.release()


def screen_snapshot():
    """Foto da tela virtual inteira (para usar como fundo da cortina)."""
    try:
        root = Gdk.get_default_root_window()
        return Gdk.pixbuf_get_from_window(root, 0, 0, root.get_width(), root.get_height())
    except Exception:
        return None


# --------------------------------------------------------------------------
# Seletor de tela — escolhe QUAL monitor ampliar
# --------------------------------------------------------------------------

class MonitorChooser(Gtk.Window):
    def __init__(self, on_pick, on_cancel, suggested=None):
        super().__init__(type=Gtk.WindowType.TOPLEVEL)
        self.on_pick = on_pick
        self.on_cancel = on_cancel
        self.mons = monitors()
        self._picked = False

        self.set_title("Lupa — escolha a tela")
        self.set_border_width(16)
        self.set_keep_above(True)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.set_can_focus(True)
        self.set_accept_focus(True)
        self.set_focus_on_map(True)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.add(box)

        titulo = Gtk.Label()
        titulo.set_markup("<b>Qual tela você quer ampliar?</b>")
        box.pack_start(titulo, False, False, 0)

        dica = Gtk.Label(label="Clique numa tela abaixo (ou aperte o número). Esc cancela.")
        dica.set_line_wrap(True)
        box.pack_start(dica, False, False, 0)

        self.buttons = []
        for mon in self.mons:
            b = Gtk.Button(label=mon.label())
            b.connect("clicked", lambda _b, m=mon: self._pick(m))
            box.pack_start(b, False, False, 0)
            self.buttons.append(b)

        self.connect("key-press-event", self._on_key)
        self.connect("destroy", self._on_destroy)

    def start(self, suggested=None):
        self.show_all()
        self.present()
        if suggested is not None and 0 <= suggested < len(self.buttons):
            self.buttons[suggested].grab_focus()
        elif self.buttons:
            self.buttons[0].grab_focus()

    def _pick(self, mon):
        self._picked = True
        self.hide()
        self.on_pick(mon)

    def _on_destroy(self, _w):
        # só cancela se a janela for fechada sem escolher uma tela
        if not self._picked:
            self.on_cancel()

    def _on_key(self, _w, event):
        kv = event.keyval
        if kv == Gdk.KEY_Escape:
            self.on_cancel()
            return True
        # números 1..9 escolhem a tela correspondente
        if Gdk.KEY_1 <= kv <= Gdk.KEY_9:
            idx = kv - Gdk.KEY_1
            if 0 <= idx < len(self.mons):
                self._pick(self.mons[idx])
                return True
        return False


# --------------------------------------------------------------------------
# Fase 1 — seleção da área (cortina com a tela visível, levemente escurecida)
# --------------------------------------------------------------------------

class Selector(Gtk.Window):
    def __init__(self, monitor, on_done, on_cancel):
        super().__init__(type=Gtk.WindowType.TOPLEVEL)
        self.monitor = monitor
        self.on_done = on_done
        self.on_cancel = on_cancel
        self.capture = WindowCapture()

        self.start = None
        self.cur = None
        self._snap = None

        self.set_decorated(False)
        self.set_keep_above(True)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_type_hint(Gdk.WindowTypeHint.UTILITY)
        self.set_can_focus(True)
        self.set_accept_focus(True)
        self.set_focus_on_map(True)

        self.area = Gtk.DrawingArea()
        self.add(self.area)
        self.area.set_can_focus(True)
        self.area.set_events(Gdk.EventMask.BUTTON_PRESS_MASK |
                             Gdk.EventMask.BUTTON_RELEASE_MASK |
                             Gdk.EventMask.POINTER_MOTION_MASK)
        self.area.connect("draw", self._draw)
        self.area.connect("button-press-event", self._on_press)
        self.area.connect("motion-notify-event", self._on_motion)
        self.area.connect("button-release-event", self._on_release)
        self.area.connect("key-press-event", self._on_key)
        self.connect("key-press-event", self._on_key)

    # -- ciclo de vida ------------------------------------------------------
    def start_selection(self):
        # snapshot ANTES de mostrar a cortina (para não capturar a própria cortina)
        self._snap = screen_snapshot()
        self.fullscreen_on_monitor(_screen(), self.monitor.index)
        self.show_all()
        self.present()
        self.area.grab_focus()
        gw = self.get_window()
        if gw is not None:
            try:
                gw.focus(Gdk.CURRENT_TIME)
            except Exception:
                pass
        # captura SÓ o Esc (não trava o teclado do resto do sistema)
        grab_escape(self._on_escape)

    def _on_escape(self):
        if self.get_window() is not None and self.get_visible():
            self.stop()
            self.on_cancel()

    def stop(self):
        release_escape()
        self.hide()

    # -- eventos ------------------------------------------------------------
    def _on_press(self, _w, event):
        if event.button != 1:
            return True
        self.start = (int(event.x), int(event.y))
        self.cur = self.start
        self.area.queue_draw()
        return True

    def _on_motion(self, _w, event):
        if self.start is None:
            return True
        self.cur = (int(event.x), int(event.y))
        self.area.queue_draw()
        return True

    def _on_release(self, _w, event):
        if self.start is None:
            return True
        self.cur = (int(event.x), int(event.y))
        rect = self._rect()
        # IMPORTANTE: calcula a região usando a ORIGEM DO MONITOR (não a posição
        # da janela). Assim não depende de get_position() e nunca cai na tela errada.
        gw = self.get_window()
        sel_xid = gw.get_xid() if gw is not None else None
        snap = self._snap
        self.stop()
        if rect is None or rect[2] < 8 or rect[3] < 8:
            self.on_cancel()
            return True
        mx, my = self.monitor.x, self.monitor.y
        region = (mx + rect[0], my + rect[1], rect[2], rect[3])
        # passa o xid da cortina (para excluí-la da captura) e o snapshot limpo
        self.on_done(region, sel_xid, snap)
        return True

    def _on_key(self, _w, event):
        if event.keyval == Gdk.KEY_Escape:
            self.stop()
            self.on_cancel()
            return True
        return False

    def _rect(self):
        if self.start is None or self.cur is None:
            return None
        x0, y0 = self.start
        x1, y1 = self.cur
        x, y = min(x0, x1), min(y0, y1)
        return (x, y, abs(x1 - x0), abs(y1 - y0))

    # -- desenho ------------------------------------------------------------
    def _draw(self, _w, cr):
        alloc = self.area.get_allocation()
        W, H = alloc.width, alloc.height
        cr.set_source_rgb(0.04, 0.04, 0.05)
        cr.paint()

        snap = self._snap
        rect = self._rect()
        mon = self.monitor

        # fundo: a tela levemente escurecida (efeito "translúcido" sem compositor)
        if snap is not None:
            try:
                base = snap.new_subpixbuf(mon.x, mon.y,
                                          min(mon.w, snap.get_width() - mon.x),
                                          min(mon.h, snap.get_height() - mon.y))
                Gdk.cairo_set_source_pixbuf(cr, base, 0, 0)
                cr.paint_with_alpha(0.45)
            except Exception:
                pass

        if rect is None:
            self._hint(cr, W, H, "Arraste para escolher a área a ampliar  •  Esc cancela")
            return

        x, y, rw, rh = rect
        # dentro do retângulo: mostra a mesma tela, porém NÍTIDA (sem escurecer)
        if snap is not None:
            try:
                sx, sy = mon.x + x, mon.y + y
                sw = min(rw, snap.get_width() - sx)
                sh = min(rh, snap.get_height() - sy)
                if sw > 0 and sh > 0:
                    sub = snap.new_subpixbuf(sx, sy, sw, sh)
                    Gdk.cairo_set_source_pixbuf(cr, sub, x, y)
                    cr.paint()
            except Exception:
                pass

        cr.set_source_rgb(0.15, 0.72, 1.0)
        cr.set_line_width(2)
        cr.rectangle(x + 1, y + 1, max(rw - 2, 0), max(rh - 2, 0))
        cr.stroke()

        label = "%d × %d" % (rw, rh)
        cr.select_font_face("Sans", 0, 1)
        cr.set_font_size(14)
        ext = cr.text_extents(label)
        bx, by = x + 2, (y - ext.height - 10 if y > 30 else y + rh + 6)
        cr.set_source_rgba(0, 0, 0, 0.75)
        cr.rectangle(bx, by, ext.width + 12, ext.height + 8)
        cr.fill()
        cr.set_source_rgb(1, 1, 1)
        cr.move_to(bx + 6, by + ext.height + 2)
        cr.show_text(label)

    def _hint(self, cr, W, H, text):
        cr.select_font_face("Sans", 0, 1)
        cr.set_font_size(20)
        ext = cr.text_extents(text)
        cr.set_source_rgba(0, 0, 0, 0.8)
        cr.rectangle(W / 2 - ext.width / 2 - 16, H / 2 - ext.height / 2 - 12,
                     ext.width + 32, ext.height + 24)
        cr.fill()
        cr.set_source_rgb(0.95, 0.95, 0.95)
        cr.move_to(W / 2 - ext.width / 2, H / 2 + ext.height / 2 - 2)
        cr.show_text(text)


# --------------------------------------------------------------------------
# Fase 2 — ampliação ao vivo, tela cheia
# --------------------------------------------------------------------------

class Zoom(Gtk.Window):
    def __init__(self, monitor, region, on_close, exclude_xid=None, fallback_snap=None):
        super().__init__(type=Gtk.WindowType.TOPLEVEL)
        self.monitor = monitor
        self.region = region        # (rx, ry, rw, rh) em coords de tela
        self.on_close = on_close
        self.exclude_xid = exclude_xid
        self.fallback_snap = fallback_snap
        self.capture = WindowCapture()
        self._src = None
        self._pb = None
        self._static = None

        self.set_decorated(False)
        self.set_keep_above(True)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_can_focus(True)
        self.set_accept_focus(True)
        self.set_focus_on_map(True)

        self.area = Gtk.DrawingArea()
        self.add(self.area)
        self.area.set_can_focus(True)
        self.area.set_events(Gdk.EventMask.BUTTON_PRESS_MASK |
                             Gdk.EventMask.BUTTON_RELEASE_MASK |
                             Gdk.EventMask.POINTER_MOTION_MASK)
        self.area.connect("draw", self._draw)
        self.area.connect("button-press-event", self._on_click)
        self.area.connect("key-press-event", self._on_key)
        self.connect("key-press-event", self._on_key)

        self._resolve_source()
        self._tick_id = None

    def _resolve_source(self):
        rx, ry, rw, rh = self.region
        cx, cy = rx + rw // 2, ry + rh // 2
        exclude = (self.exclude_xid,) if self.exclude_xid else ()
        xid, geom = window_at(cx, cy, exclude=exclude)
        self._src = (xid, geom) if xid else None
        if self._src is None:
            # sem janela de app: usa uma foto estática da região (nunca fica preto).
            # Prefere o snapshot limpo (tirado antes da cortina aparecer).
            snap = self.fallback_snap or screen_snapshot()
            if snap is not None:
                try:
                    sw = min(rw, snap.get_width() - rx)
                    sh = min(rh, snap.get_height() - ry)
                    if sw > 0 and sh > 0:
                        self._static = snap.new_subpixbuf(rx, ry, sw, sh)
                except Exception:
                    self._static = None

    def start_zoom(self):
        self.fullscreen_on_monitor(_screen(), self.monitor.index)
        self.show_all()
        self.present()
        self.area.grab_focus()
        gw = self.get_window()
        if gw is not None:
            try:
                gw.focus(Gdk.CURRENT_TIME)
            except Exception:
                pass
        # captura SÓ o Esc — deixa você usar o teclado normalmente em outras telas
        grab_escape(self._on_escape)
        self._tick_id = GLib.timeout_add(16, self._tick)   # ~60 fps

    def _on_escape(self):
        if self.get_window() is not None and self.get_visible():
            self.stop()
            self.on_close()

    def stop(self):
        if self._tick_id is not None:
            GLib.source_remove(self._tick_id)
            self._tick_id = None
        release_escape()
        self.hide()

    def _on_key(self, _w, event):
        if event.keyval == Gdk.KEY_Escape:
            self.stop()
            self.on_close()
            return True
        return False

    def _on_click(self, _w, _event):
        self.stop()
        self.on_close()
        return True

    def _tick(self):
        rx, ry, rw, rh = self.region
        pb = None
        if self._src:
            xid, geom = self._src
            pb = self.capture.grab(xid, rx - geom[0], ry - geom[1], rw, rh)
        if pb is None:
            pb = self._static
        self._pb = pb
        self.area.queue_draw()
        return True

    def _draw(self, _w, cr):
        alloc = self.area.get_allocation()
        W, H = alloc.width, alloc.height
        cr.set_source_rgb(0, 0, 0)
        cr.paint()
        pb = self._pb
        if pb is None:
            return
        rw, rh = self.region[2], self.region[3]
        scale = min(W / rw, H / rh)
        dw, dh = max(int(rw * scale), 1), max(int(rh * scale), 1)
        dx, dy = (W - dw) // 2, (H - dh) // 2
        scaled = pb.scale_simple(dw, dh, GdkPixbuf.InterpType.BILINEAR)
        if scaled is not None:
            Gdk.cairo_set_source_pixbuf(cr, scaled, dx, dy)
            cr.paint()


# --------------------------------------------------------------------------
# App
# --------------------------------------------------------------------------

class Lupa:
    def __init__(self, monitor=None, autoregion=None):
        self.forced_monitor = monitor
        self.autoregion = autoregion
        self.chooser = None
        self.selector = None
        self.zoom = None

    def _monitor_by_index(self, idx):
        mons = monitors()
        if 0 <= idx < len(mons):
            return mons[idx]
        return mons[0]

    def run(self):
        if self.autoregion:
            mon = monitor_under_point(self.autoregion[0] + self.autoregion[2] // 2,
                                      self.autoregion[1] + self.autoregion[3] // 2)
            self._open_zoom(self.autoregion, mon)
        elif self.forced_monitor is not None:
            mon = self._monitor_by_index(self.forced_monitor)
            self._start_selector(mon)
        else:
            pos = pointer_position()
            suggested = monitor_under_point(*pos).index if pos else 0
            self.chooser = MonitorChooser(self._on_monitor_picked, self._cancel,
                                          suggested=suggested)
            self.chooser.start(suggested=suggested)
        Gtk.main()

    def _on_monitor_picked(self, mon):
        if self.chooser is not None:
            self.chooser.destroy()
            self.chooser = None
        self._start_selector(mon)

    def _start_selector(self, mon):
        self.selector = Selector(
            mon,
            lambda region, sel_xid, snap: self._open_zoom(region, mon, sel_xid, snap),
            self._cancel)
        self.selector.start_selection()

    def _open_zoom(self, region, mon, exclude_xid=None, fallback_snap=None):
        if self.selector is not None:
            self.selector.stop()
            self.selector.destroy()
            self.selector = None
        self.zoom = Zoom(mon, region, self._close,
                         exclude_xid=exclude_xid, fallback_snap=fallback_snap)
        self.zoom.start_zoom()

    def _close(self):
        if self.zoom is not None:
            self.zoom.destroy()
            self.zoom = None
        Gtk.main_quit()

    def _cancel(self):
        Gtk.main_quit()


# --------------------------------------------------------------------------
# Teste automático do motor de captura (não precisa de mouse)
# --------------------------------------------------------------------------

def selftest():
    print("Selftest: criando janela de origem animada…")
    src = Gtk.Window()
    src.set_default_size(500, 400)
    src.move(60, 60)
    src.set_keep_above(True)
    state = {"i": 0}
    area = Gtk.DrawingArea()
    src.add(area)

    def draw(_w, cr):
        i = state["i"] % 360
        cr.set_source_rgb(i / 360.0, 0.5, 1 - i / 360.0)
        cr.paint()

    def tick():
        state["i"] += 3
        area.queue_draw()
        return True

    area.connect("draw", draw)
    src.show_all()
    GLib.timeout_add(16, tick)

    result = {"ok": False, "msg": "timeout"}
    capture = WindowCapture()

    def run():
        import time
        xid = src.get_window().get_xid()
        frames, times, colors = [], [], set()
        t0 = time.time()
        for _ in range(60):
            t = time.time()
            pb = capture.grab(xid, 50, 50, 200, 150)
            times.append(time.time() - t)
            if pb is not None:
                p = pb.get_pixels()
                n = pb.get_n_channels()
                rs = pb.get_rowstride()
                o = 75 * rs + 100 * n
                colors.add((p[o], p[o + 1], p[o + 2]))
                frames.append(pb)
            # bombeia o loop de eventos para a animação de origem progredir
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
            time.sleep(0.02)   # deixa a animação progredir entre amostras
        dt = time.time() - t0
        fps = len(times) / sum(times) if sum(times) else 0   # throughput de captura
        avg = (sum(times) / len(times) * 1000) if times else 0
        varied = len(colors) > 5
        nonblack = any(sum(c) > 40 for c in colors)
        print("  frames capturados : %d/60" % len(frames))
        print("  cores distintas    : %d" % len(colors))
        print("  velocidade         : %.1f ms/frame (~%.0f fps)" % (avg, fps))
        print("  animando (varia)   : %s" % ("sim" if varied else "NÃO"))
        print("  conteúdo não-preto : %s" % ("sim" if nonblack else "NÃO"))
        result["ok"] = len(frames) >= 55 and varied and nonblack and fps >= 20
        result["msg"] = "ok" if result["ok"] else "falhou"
        Gtk.main_quit()

    GLib.timeout_add(800, run)
    Gtk.main()
    print("\nRESULTADO: %s" % ("PASS ✅" if result["ok"] else "FAIL ❌ (%s)" % result["msg"]))
    return 0 if result["ok"] else 1


def parse_autoregion(text):
    parts = [int(v) for v in re.split(r"[,\s]+", text.strip()) if v]
    if len(parts) != 4:
        raise argparse.ArgumentTypeError("esperado X,Y,W,H")
    return tuple(parts)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Lupa: amplia uma região da tela ao vivo.")
    parser.add_argument("--monitor", type=int, default=None,
                        help="índice do monitor para a seleção (0 = principal)")
    parser.add_argument("--autoregion", type=parse_autoregion, default=None,
                        help="abre direto ampliando X,Y,W,H (coords de tela)")
    parser.add_argument("--selftest", action="store_true",
                        help="roda um teste automático do motor de captura")
    args = parser.parse_args(argv)

    if args.selftest:
        return selftest()

    Lupa(monitor=args.monitor, autoregion=args.autoregion).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())