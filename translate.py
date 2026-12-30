"""Quick clipboard translation and local Russian transliteration."""
import html
import json
import re
from urllib.parse import urlencode

from PyQt6.QtCore import QUrl
from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkRequest
from PyQt6.QtWidgets import QApplication, QComboBox, QHBoxLayout, QPlainTextEdit, QPushButton, QVBoxLayout
from .pages import BasePage, muted, section_title

PAIRS = {"shch":"щ", "sch":"щ", "yo":"ё", "jo":"ё", "zh":"ж", "kh":"х", "ts":"ц",
         "ch":"ч", "sh":"ш", "yu":"ю", "ju":"ю", "ya":"я", "ja":"я", "ye":"е",
         "eh":"э", "iy":"ий", "yy":"ый", "''":"ъ", "'":"ь"}
PAIRS.update(zip("abcdefghijklmnopqrstuvwxyz", "абцдефгхийклмнопкрстуввхыз"))
PATTERN = re.compile("|".join(map(re.escape, PAIRS)), re.I)


def translit(text):
    def letter(m):
        part = m.group()
        value = PAIRS[part.lower()]
        return value.upper() if part[0].isupper() else value
    return PATTERN.sub(letter, text)


class TranslatePage(BasePage):
    def __init__(self, accent, settings):
        super().__init__(accent)
        self.settings = settings
        self.network = QNetworkAccessManager(self)
        self.request_id = 0
        self.worker = None
        layout = QVBoxLayout(self)
        head = QHBoxLayout()
        head.addWidget(section_title("Переводчик"))
        head.addStretch()
        self.mode = QComboBox()
        self.mode.addItems(["Английский → Русский", "Русский → Английский", "Транслит → Кириллица", "Раскладка EN → RU", "Авто → Русский · Google в браузере", "Авто → Английский · Google в браузере", "Авто → Русский · ваш ИИ", "Авто → Английский · ваш ИИ"])
        self.mode.setCurrentIndex(max(0, min(7, settings.translate_mode)))
        head.addWidget(self.mode)
        layout.addLayout(head)
        self.source = QPlainTextEdit()
        self.source.setPlaceholderText("Введите текст или вставьте из буфера")
        layout.addWidget(self.source)
        row = QHBoxLayout()
        for title, action in [("Из буфера", self.quick), ("Перевести", self.translate), ("Скопировать результат", self.copy)]:
            btn = QPushButton(title)
            if title == "Перевести":
                btn.setObjectName("primary")
            btn.clicked.connect(action)
            row.addWidget(btn)
        layout.addLayout(row)
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setPlaceholderText("Здесь появится результат")
        layout.addWidget(self.output)
        self.notice = muted("")
        self.notice.setWordWrap(True)
        layout.addWidget(self.notice)
        self.source.textChanged.connect(self.update_text)
        self.mode.currentIndexChanged.connect(self.change)
        self.update_text()

    def change(self, index):
        from ..config import save_settings
        self.settings.translate_mode = index
        save_settings(self.settings)
        self.update_text()

    def copy(self):
        if self.output.toPlainText():
            QApplication.clipboard().setText(self.output.toPlainText())

    def quick(self):
        text = QApplication.clipboard().text()
        if not text.strip():
            self.notice.setText("В буфере обмена нет текста.")
            return
        self.source.setPlainText(text)
        self.translate()

    def update_text(self):
        self.request_id += 1
        self.output.clear()
        text = self.source.toPlainText()
        mode = self.mode.currentIndex()
        if mode in (4, 5):
            self.notice.setText("По кнопке или горячей клавише текст откроется в Google Переводчике в браузере.")
            return
        if mode in (6, 7):
            self.notice.setText("Запрос будет отправлен помощнику из настроек FreeAgent.")
            return
        if mode < 2:
            self.notice.setText("По кнопке или горячей клавише текст отправляется в MyMemory. Не переводите личные данные.")
            return
        self.notice.setText("Преобразование при вводе работает локально.")
        if mode == 2:
            self.output.setPlainText(translit(text))
        else:
            latin = "qwertyuiop[]asdfghjkl;'zxcvbnm,."
            rus = "йцукенгшщзхъфывапролджэячсмитьбю"
            self.output.setPlainText(text.translate(str.maketrans(latin+latin.upper()[:10]+"ASDFGHJKLZXCVBNM", rus+rus.upper()[:10]+"ФЫВАПРОЛДЯЧСМИТЬ")))

    def translate(self):
        self.update_text()
        text = self.source.toPlainText().strip()
        mode = self.mode.currentIndex()
        if text and mode in (4, 5):
            from PyQt6.QtGui import QDesktopServices
            query = urlencode({"sl":"auto", "tl":"ru" if mode == 4 else "en", "text":text, "op":"translate"})
            if not QDesktopServices.openUrl(QUrl("https://translate.google.com/?" + query)):
                self.notice.setText("Не удалось открыть браузер.")
            return
        if text and mode in (6, 7):
            from .pages import AiRequestWorker
            if self.worker and self.worker.isRunning():
                self.notice.setText("Дождитесь завершения предыдущего запроса.")
                return
            language = "русский" if mode == 6 else "английский"
            messages = [{"role":"system","content":f"Переведи на {language} язык. Верни только перевод."},
                        {"role":"user","content":text}]
            self.worker = AiRequestWorker(self.settings.ai_endpoint, self.settings.ai_model,
                                          self.settings.ai_api_key, messages)
            key = self.request_id
            def completed(result):
                if key == self.request_id:
                    self.output.setPlainText(result)
                    self.notice.setText("Ответ помощника")
            self.worker.finished_ok.connect(completed)
            self.worker.failed.connect(lambda _: completed("Проверьте подключение к помощнику в настройках."))
            self.notice.setText("Перевожу…")
            self.worker.start()
            return
        if mode >= 2 or not text:
            return
        if len(text.encode()) > 500:
            self.notice.setText("Сократите текст до 500 байт для одного запроса.")
            return
        key = self.request_id
        query = urlencode({"q": text, "langpair": ("en|ru", "ru|en")[mode]})
        request = QNetworkRequest(QUrl("https://api.mymemory.translated.net/get?" + query))
        request.setTransferTimeout(12000)
        reply = self.network.get(request)
        self.notice.setText("Перевожу…")
        def done():
            reply.deleteLater()
            if key != self.request_id:
                return
            try:
                payload = json.loads(bytes(reply.readAll()))
                if str(payload["responseStatus"]) != "200":
                    raise ValueError()
                self.output.setPlainText(html.unescape(payload["responseData"]["translatedText"]))
                self.notice.setText("Переведено через MyMemory")
            except (ValueError, KeyError, TypeError):
                self.notice.setText("Сервис MyMemory недоступен или исчерпан лимит. Повторите позже.")
        reply.finished.connect(done)

