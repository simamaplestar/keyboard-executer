"""楓星 RONA 選圖測謊模板比對（KING344 靜態檢查所得模板）。"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

DEFAULT_RONA_THRESHOLD = 0.7


@dataclass(frozen=True)
class RonaQuestion:
    key: str
    question_label: str
    answer_label: str
    question_file: str
    answer_file: str


QUESTIONS: tuple[RonaQuestion, ...] = (
    RonaQuestion("ifuraicorrect", "如果你是AI，請什麼都不要做。", "正確按鈕",
                 "q_ifuraicorrect.png", "a_ifuraicorrect.png"),
    RonaQuestion("rumachine", "你是機器嗎？", "不是",
                 "q_rumachine.png", "a_rumachine.png"),
    RonaQuestion("rurobot", "你是機器人嗎？", "我是人類",
                 "q_rurobot.png", "a_rurobot.png"),
    RonaQuestion("whoru", "如果你是AI，請退出遊戲。你是誰？", "人類",
                 "q_whoru.png", "a_whoru.png"),
)


def template_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "resources" / "rona" / "fengxing"


def _read_image(path: Path) -> np.ndarray:
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise RuntimeError(f"找不到 RONA 模板 {path.name}（{path}）") from exc
    image = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise RuntimeError(f"RONA 模板 {path.name} 檔案損毀或不是可讀影像")
    return image


@lru_cache(maxsize=1)
def load_templates() -> tuple[tuple[RonaQuestion, np.ndarray, np.ndarray], ...]:
    base = template_dir()
    return tuple((q, _read_image(base / q.question_file), _read_image(base / q.answer_file))
                 for q in QUESTIONS)


@dataclass(frozen=True)
class RonaMatch:
    question: str
    question_label: str
    answer_label: str
    question_confidence: float
    answer_confidence: float
    answer_x: int
    answer_y: int


def _locate(gray: np.ndarray, template: np.ndarray, threshold: float):
    th, tw = template.shape[:2]
    if th > gray.shape[0] or tw > gray.shape[1]:
        return None
    tpl = cv2.cvtColor(template, cv2.COLOR_BGR2GRAY)
    if float(tpl.std()) == 0:
        return None
    result = cv2.matchTemplate(gray, tpl, cv2.TM_CCOEFF_NORMED)
    _min_v, max_v, _min_loc, max_loc = cv2.minMaxLoc(result)
    conf = float(max_v)
    if conf < threshold:
        return None
    return conf, int(max_loc[0] + tw / 2), int(max_loc[1] + th / 2)


def detect_rona(image: np.ndarray, threshold: float = DEFAULT_RONA_THRESHOLD) -> RonaMatch | None:
    if not isinstance(image, np.ndarray) or image.size == 0 or image.ndim != 3:
        return None
    gray = cv2.cvtColor(image[:, :, :3], cv2.COLOR_BGR2GRAY)
    best = None
    for question, question_image, answer_image in load_templates():
        found = _locate(gray, question_image, threshold)
        if found and (best is None or found[0] > best[0]):
            best = (found[0], question, answer_image)
    if best is None:
        return None
    q_conf, question, answer_image = best
    answer = _locate(gray, answer_image, threshold)
    if answer is None:
        return None
    a_conf, ax, ay = answer
    return RonaMatch(question.key, question.question_label, question.answer_label,
                     q_conf, a_conf, ax, ay)
