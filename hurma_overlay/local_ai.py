"""Offline text fallback for the legacy local connection."""
import subprocess
import tempfile
from pathlib import Path

from .config import ROOT

ENGINE = ROOT / "local-ai" / "llama-completion.exe"
MODEL = ENGINE.with_name("qwen.gguf")


def available():
    return ENGINE.is_file() and MODEL.is_file()


def complete(messages):
    instruction = ""
    if messages and messages[0]["role"] == "system":
        instruction = messages[0]["content"]
        messages = messages[1:]
    history = []
    budget = 5400
    for msg in reversed(messages):
        body = msg["content"]
        if not isinstance(body, str):
            if not history:
                raise ValueError("Локальная Qwen поддерживает только текст. Для картинок выберите модель с поддержкой изображений.")
            break
        body = body.replace("<|", "< |")[:budget]
        history.append(f'<|im_start|>{msg["role"]}\n{body}<|im_end|>\n')
        budget -= len(body) + 32
        if budget <= 0 or len(history) >= 12:
            break
    system = instruction or "Ты локальный ИИ-помощник. Отвечай кратко на языке пользователя. У тебя нет доступа к компьютеру или интернету."
    prompt = (f"<|im_start|>system\n{system}<|im_end|>\n" + "".join(reversed(history)) + "<|im_start|>assistant\n")
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "prompt.txt"
        path.write_bytes(prompt.encode("utf-8"))
        result = subprocess.run(
            [str(ENGINE), "-m", str(MODEL), "-f", str(path), "--no-conversation",
             "--no-display-prompt", "--no-warmup", "--no-escape",
             "-c", "8192", "-n", "512", "-t", "4", "--temp", "0.35"],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=180,
            creationflags=subprocess.CREATE_NO_WINDOW, cwd=ENGINE.parent)
    text = result.stdout.decode("utf-8", "replace").split("<|im_end|>")[0].strip().removesuffix("[end of text]").strip()
    if result.returncode or not text:
        raise RuntimeError(f"Не удалось получить ответ Qwen (код {result.returncode}). Проверьте папку local-ai.")
    return text
