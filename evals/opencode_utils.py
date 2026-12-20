import json
import os
import shutil
import subprocess
import threading
from pathlib import Path


DEFAULT_TIMEOUT_SEC = 1800


def resolve_opencode_cmd() -> str:
    """
    Находит исполняемый файл OpenCode CLI.
    """
    explicit = os.environ.get("OPENCODE_CMD", "").strip()
    if explicit:
        p = Path(explicit)
        if not p.exists():
            raise RuntimeError(
                f"OPENCODE_CMD указывает на несуществующий файл: {explicit}"
            )
        return str(p)

    found = shutil.which("opencode")
    if found:
        return found

    if os.name == "nt":
        candidates = []
        appdata = os.environ.get("APPDATA")
        if appdata:
            candidates.append(Path(appdata) / "npm")
        local = os.environ.get("LOCALAPPDATA")
        if local:
            candidates.append(Path(local) / "Programs" / "opencode")
            candidates.append(Path(local) / "pnpm")
        candidates.append(Path.home() / ".opencode" / "bin")
        candidates.append(Path.home() / "scoop" / "shims")

        for folder in candidates:
            if not folder.exists():
                continue
            for name in (
                "opencode.exe",
                "opencode.cmd",
                "opencode.bat",
                "opencode.ps1",
            ):
                candidate = folder / name
                if candidate.exists():
                    return str(candidate)

    raise RuntimeError(
        "OpenCode CLI не найден.\n"
        "Установите его, например:\n"
        "  npm i -g opencode-ai\n"
        "Или задайте переменную окружения OPENCODE_CMD."
    )


def build_opencode_command(agent: str | None = None) -> list[str]:
    """
    Команда запуска OpenCode БЕЗ prompt в аргументах.

    Prompt передаётся через stdin, чтобы cmd.exe не ломал многострочный текст
    (на Windows многострочный аргумент обрезается на первом переводе строки).
    """
    cmd = resolve_opencode_cmd()

    args = [cmd, "run", "--format", "json"]

    if agent:
        args.extend(["--agent", agent])

    if os.name == "nt" and cmd.lower().endswith((".cmd", ".bat")):
        comspec = os.environ.get("ComSpec", r"C:\Windows\System32\cmd.exe")
        return [comspec, "/c", *args]

    return args


def _kill_process_tree(process: subprocess.Popen) -> None:
    """
    На Windows kill() убивает только cmd.exe, но не дочерний node-процесс.
    Поэтому используем taskkill /T.
    """
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(process.pid)],
                capture_output=True,
                text=True,
                timeout=30,
            )
        else:
            process.kill()
    except Exception:
        try:
            process.kill()
        except Exception:
            pass


def run_opencode(
    prompt: str,
    cwd: Path,
    on_event=None,
    agent: str | None = None,
    timeout: int = DEFAULT_TIMEOUT_SEC,
) -> tuple[int, list[str], str, str, list[str]]:
    """
    Запускает OpenCode, передавая prompt через stdin.

    Возвращает:
      (
        return_code,
        text_parts,
        non_json_stdout,
        stderr_text,
        error_events
      )
    """
    args = build_opencode_command(agent)

    print("OpenCode command:")
    print(" ".join(args))
    print(f"(prompt передаётся через stdin, timeout={timeout}s)")
    print()

    try:
        process = subprocess.Popen(
            args,
            cwd=str(cwd),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
    except FileNotFoundError as error:
        raise RuntimeError(
            f"Не удалось запустить OpenCode: {error}"
        ) from error

    text_parts: list[str] = []
    non_json_lines: list[str] = []
    stderr_chunks: list[str] = []
    error_events: list[str] = []

    timed_out = {"fired": False}

    def _on_timeout() -> None:
        timed_out["fired"] = True
        _kill_process_tree(process)

    timer = threading.Timer(timeout, _on_timeout)
    timer.daemon = True
    timer.start()

    # ---------------------------------------------------------
    # Запись prompt в stdin в отдельном потоке
    # ---------------------------------------------------------

    def _feed_stdin(pipe) -> None:
        if pipe is None:
            return
        try:
            pipe.write(prompt)
        except Exception:
            pass
        finally:
            try:
                pipe.close()
            except Exception:
                pass

    stdin_thread = threading.Thread(
        target=_feed_stdin,
        args=(process.stdin,),
        daemon=True,
    )
    stdin_thread.start()

    # ---------------------------------------------------------
    # Фоновое чтение stderr
    # ---------------------------------------------------------

    def _drain_stderr(pipe) -> None:
        if pipe is None:
            return
        try:
            for chunk in pipe:
                stderr_chunks.append(chunk)
        except Exception:
            pass

    stderr_thread = threading.Thread(
        target=_drain_stderr,
        args=(process.stderr,),
        daemon=True,
    )
    stderr_thread.start()

    # ---------------------------------------------------------
    # Чтение JSON-событий из stdout
    # ---------------------------------------------------------

    if process.stdout:
        for line in process.stdout:
            line = line.strip()
            if not line:
                continue

            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                non_json_lines.append(line)
                print(
                    f"[NON-JSON STDOUT] {line[:300]}",
                    flush=True,
                )
                continue

            event_type = event.get("type")
            part = event.get("part") or {}

            if event_type == "error":
                error_text = json.dumps(event, ensure_ascii=False)
                error_events.append(error_text)
                print(f"[OPENCODE ERROR EVENT] {error_text}", flush=True)

            elif event_type == "text":
                text = part.get("text")
                if text:
                    text_parts.append(text)

            if on_event is not None:
                try:
                    on_event(event)
                except Exception:
                    pass

    return_code = process.wait()
    timer.cancel()
    stdin_thread.join(timeout=5)
    stderr_thread.join(timeout=5)

    if timed_out["fired"]:
        message = f"TIMEOUT after {timeout}s"
        error_events.append(
            json.dumps(
                {"type": "error", "error": {"message": message}},
                ensure_ascii=False,
            )
        )

    return (
        return_code,
        text_parts,
        "\n".join(non_json_lines),
        "".join(stderr_chunks).strip(),
        error_events,
    )