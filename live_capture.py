"""Observe the foreground StarCraft window during an automatic-save session."""
from language import tr, ENGLISH
import re
import threading
import time
from pathlib import Path


def prompt_count(lines):
    text = ' '.join(lines)
    if not re.search(r'backspace', text, re.I) or not re.search(r'enter', text, re.I):
        return None
    matches = set(re.findall(r'(?<!\d)(\d{1,2})\s*/\s*(\d{1,2})(?!\d)', text))
    if len(matches) != 1:
        return None
    count, total = map(int, matches.pop())
    return (count, total) if 0 <= count <= total <= 64 and total >= 5 else None


def monitor(window, cfg, cancel):
    from PIL import ImageGrab
    import numpy as np
    from recognition import Reader, url_project

    try:
        keyboard = window.typer.backend
        if keyboard is None:
            raise OSError(tr('게임 키보드 연결을 확인해 주세요.'))
        reader = Reader()
        lock = threading.Lock()

        def observe(target):
            with lock:
                if cancel.is_set() or keyboard.target() != target:
                    return None, []
                image = ImageGrab.grab(window=target[0]).convert('RGB')
                rows, _ = reader.engine(np.asarray(image)[:, :, ::-1].copy())
                if keyboard.target() != target or cancel.is_set():
                    return None, []
                return image, [str(row[1]) for row in (rows or []) if row[2] >= .82]

        captured = set()
        latched = set()
        away = {}
        while not cancel.wait(.75) and not window.closing.is_set():
            target = keyboard.target()
            if not target[0] or not keyboard.is_game(target):
                continue
            # The typing thread performs its own observations while entering a code.
            if window.typer.thread and window.typer.thread.is_alive():
                continue
            image, lines = observe(target)
            state = prompt_count(lines)
            if state:
                away[target] = 0
            elif lines:
                away[target] = away.get(target, 0) + 1
                if away[target] >= 3:
                    latched.discard(target)
            if state and state[0] == 0 and target not in latched and window.current_save:
                total = state[1]

                def read_count(target=target, total=total):
                    current = prompt_count(observe(target)[1])
                    return current[0] if current and current[1] == total else None

                latched.add(target)
                window.events.put(('live_prompt', dict(session=cancel, target=target,
                                  total=total, reader=read_count)))
            if not image or not any(url_project(line) for line in lines):
                continue
            # A visible map URL alone is insufficient to submit a code.
            import tempfile
            with tempfile.TemporaryDirectory() as directory:
                sample = Path(directory) / 'screen.png'
                image.save(sample)
                result = reader.read_fast(sample)
                key = (target, result.project, result.code)
                if not result.confident or not result.project or key in captured:
                    continue
                captured.add(key)
                latched.discard(target)
                image.save(Path(cfg['folder']) / f'SCRMaps-{time.time_ns()}.png')
    except Exception as exc:
        window.events.put(('log', {'text': (f'Game detection stopped · {exc}' if ENGLISH else f'게임 화면 자동 감지 중지 · {exc}')}))
