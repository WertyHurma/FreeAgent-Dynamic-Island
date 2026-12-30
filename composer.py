"""Build an isolated-world script for the selected chat composer."""
import json


def script(stage, text, image, url):
    args = json.dumps([stage, text, image, url.toString()])
    return _COMPOSE + "(" + args + ")"


_COMPOSE = r"""
(([stage, text, image, url]) => {
    if (location.origin !== new URL(url).origin || document.readyState === 'loading')
        return 'retry';
    const visible = e => {
        const r = e.getBoundingClientRect();
        const style = getComputedStyle(e);
        return r.width > 8 && r.height > 8 && style.visibility === 'visible'
            && style.opacity !== '0' && !e.closest('[inert],[aria-hidden=true]');
    };
    const selector = 'textarea,input[type=text],[contenteditable=true],[contenteditable=""],[contenteditable=plaintext-only]';
    const fields = [...document.querySelectorAll(selector)].filter(e =>
        visible(e) && !e.disabled && !e.readOnly && !e.matches('[aria-disabled=true]')
        && !e.closest('[role=search]') && !e.form?.querySelector('input[type=password]')
        && !/search|поиск/i.test([e.id,e.name,e.placeholder,e.ariaLabel].join(' ')));
    const score = e => (/prompt|composer|message|chat|запрос|сообщени|спроси/i.test(
        [e.id,e.className,e.placeholder,e.ariaLabel,e.dataset.placeholder].join(' ')) ? 10000 : 0)
        + e.getBoundingClientRect().bottom;
    const field = fields.sort((a,b) => score(b)-score(a))[0];
    if (!field) return 'retry';
    const native = field.matches('textarea,input');
    const value = () => (native ? field.value : field.innerText).replace(/\r/g,'').trim();
    if (stage === 'submit') {
        if (document.activeElement !== field || value() !== text.trim()) return 'changed';
        const scope = field.closest('form') || field.parentElement?.parentElement;
        const buttons = [...(scope || document).querySelectorAll('button,[role=button]')];
        const send = buttons.find(b => visible(b) &&
            /^(send|отправить)( сообщение| запрос| message| prompt)?$|send-button|send_message/i.test(
                (b.getAttribute('aria-label') || b.title || b.dataset.testid || b.innerText || '').trim()));
        if (!send) return 'enter';
        if (send.disabled || send.getAttribute('aria-disabled') === 'true') return 'retry';
        send.click();
        return 'sent';
    }
    if (stage === 'checkPaste') return globalThis.freeAgentImage ? 'pasted' : 'missing';
    if (stage === 'focus' && image) {
        field.click();
        globalThis.freeAgentImage = false;
        globalThis.freeAgentListener?.abort();
        globalThis.freeAgentListener = new AbortController();
        window.addEventListener('paste', e => {
            if (e.composedPath().includes(field) && [...e.clipboardData.items].some(i => i.type.startsWith('image/')))
                globalThis.freeAgentImage = true;
        }, {capture:true, signal:globalThis.freeAgentListener.signal});
    }
    if (stage === 'confirm' && document.activeElement !== field) return 'refocus';
    field.focus();
    if (document.activeElement !== field) return 'retry';
    if (!text && !image) return 'focused';
    if (value()) return 'changed';
    if (stage === 'focus' && image) return 'prepared';
    if (stage === 'confirm') return 'paste';
    if (!text) return 'draft';
    if (native) {
        const setter = Object.getOwnPropertyDescriptor(field.tagName === 'INPUT' ? HTMLInputElement.prototype : HTMLTextAreaElement.prototype, 'value').set;
        setter.call(field, text);
        field.setSelectionRange(text.length, text.length);
        field.dispatchEvent(new InputEvent('input',{bubbles:true,inputType:'insertText',data:text}));
    } else {
        const range = document.createRange();
        range.selectNodeContents(field);
        range.collapse(false);
        const selection = getSelection();
        selection.removeAllRanges();
        selection.addRange(range);
        if (!document.execCommand('insertText',false,text)) return 'changed';
    }
    if (value() !== text.trim()) return 'changed';
    return image ? 'draft' : 'filled';
})
"""
