"""Rules the app enforces itself, whatever the model says.

Each check returns None (go ahead), Ask(reason) (the person must approve) or raises Refused.
"""
from __future__ import annotations

import ctypes
import os
import re
from dataclasses import dataclass, replace
from pathlib import Path
from urllib.parse import unquote, urlparse

from .fits import harsh
from .uia import PRESSABLE, Element
from .win32 import Window


@dataclass(frozen=True)
class Ask:
    reason: str
    kind: str = ""  # one of KINDS, if it can't be taken back or speaks for the user
    warning: str = ""  # what doesn't fit the request
    also: str = ""  # its kind where every such step gets the pause, not only what is final
    whole: str = ""  # the reason uncut, where a long command had to be shortened to be read in time


# What gets the pause. The list follows what OpenAI and Google tell developers to confirm right before the final step
# of computer use: messages, payments, deleting, submitting, terms, new software, subscriptions, and access for others.
KINDS = ("send", "pay", "delete", "run", "allow", "power", "submit", "agree", "install", "subscribe", "share", "connect")
LASTING = {
    "send": r"send|post|publish|tweet",
    "delete": r"delete|erase|discard|empty|uninstall|wipe|permanently|don'?t save|factory reset|can'?(?:no)?t be undone",
    "run": r"enable (?:all )?(?:content|macros)|run macro",
    "pay": r"pay|buy|purchase|place (?:the |your |my )?(?:order|bid)|order now|transfer|donate|withdraw|"
           r"(?:complete|finish|finali[sz]e|confirm) (?:the |your |my )?(?:order|purchase|payment|checkout|transaction)",
    "submit": r"submit|apply now|register|rsvp|book now|reserve|(?:confirm|complete|finish) (?:the |your |my )?(?:booking|reservation|appointment|application|registration)|"
              r"turn in|hand in|approve|reject|confirm (?:squash and |rebase and )?merge|deploy(?= now| to | site| project| changes|\W*$)|file (?:the |your |my )?(?:claim|return|complaint)",
    "agree": r"i agree|agree(?: (?:and|to)\b.*)?|i accept|accept (?:all|the|these|terms|and)\b.*|accept|sign (?:the )?(?:document|contract|agreement)|sign and \w+",
    "install": r"install|run anyway|open anyway|keep anyway|add extension|add to (?:chrome|edge|firefox)|enable extension",
    "subscribe": r"subscribe|unsubscribe|start (?:my |your )?(?:free )?trial|renew",
    "share": r"make (?:it |this )?public|(?:grant|give|change|request) access|(?:change|update|save) permissions?|invite|authori[sz]e",
}
ABOUT = re.compile(r"(?:view|see|show|read|open|new|edit|sort|go to|undo|schedule|all|about)\b(?! anyway)|"
                   r"(?:installed|registered|subscribed|submitted|approved|rejected|invited|reserved)\b|"
                   r"(?:un)?install(?:ation|ed|er|ers|ing)\b|uninstall (?:or|an?|updates|history)\b|install (?:folder|options|location|settings)\b|reject (?:all|cookies|non)\b|register(?:ed|s)?\W+(?:trade|editor)|submit\w* (?:a|an|new)\b", re.I)


POWER = re.compile(r"^\W*(?:(?:update|install|yes)\W+(?:and\W+)?)?(shut ?down|restart|reboot|sign out|log ?off)(?:\W+(?:now|anyway|windows|computer|(?:this |the |your )?pc))*\W*$", re.I)
WINDOWS_ITSELF = {"explorer.exe", "startmenuexperiencehost.exe", "shellexperiencehost.exe", "shellhost.exe", "searchhost.exe", "systemsettings.exe", "lockapp.exe"}


def ends_session(chain: list[Element] | None, win: Window) -> str:
    """Whether pressing this shuts down, restarts or signs out. Signing out of a website doesn't count."""
    for e in (chain or [])[:2]:
        if m := POWER.match(plain(e.name or "")):
            if not re.match(r"sign|log", m[1], re.I) or win.process.lower() in WINDOWS_ITSELF:
                return e.name
    return "OK" if re.match(r"shut ?down windows$", win.title.strip(), re.I) and (chain or [None])[0] and not re.search(r"cancel|help", chain[0].name or "", re.I) else ""


def lasting(label: str, whole: bool = False) -> str:
    """Whether a button does something that can't be taken back. Its verb comes early: “Send now”, “Yes, delete”, “Confirm and pay”.
    With `whole`, the text is a question, where it can be anywhere."""
    label = label.replace("’", "'").replace("&", "").strip()
    if not whole and ABOUT.match(label):
        return ""
    before = r"\b" if whole or re.match(r"\W*yes\b", label, re.I) else r"^\W*(?:[\w']+\W+){0,2}"  # “Yes, …” is an answer, and says as a sentence what to
    if whole and re.search(r"\breplace\b|\boverwrite\b|already exists", label, re.I):
        return "delete"
    found = [(m.end(), kind) for kind, verbs in LASTING.items() if (m := re.search(rf"{before}(?:{verbs})\b", label, re.I))]
    return min(found)[1] if found else ""  # “Delete post” deletes


class Refused(RuntimeError):
    pass


# Steps that computer use leaves to the person: going past a security warning, and the last step of a new password.
UNSAFE = re.compile(r"\b(?:proceed|continue|go on|visit|go)\b.{0,60}\b(?:unsafe|insecure)\b|\b(?:web ?)?(?:site|page)\b.{0,20}\bnot recommended\b|accept the risk|ignore (?:the )?(?:warning|risk)|"
                    r"\bvisit (?:this )?unsafe\b|\bbypass\b.{0,20}\b(?:warning|protection|security|paywall)\b", re.I)
NEW_PASSWORD = re.compile(r"^\W*(?:change|update|set|create|confirm)\b.{0,16}\bpass(?:word|code|phrase)\b(?!.*\?)", re.I)
FINISHES = re.compile(r"^\W*(?:save|submit|confirm|change|update|done|finish|continue|next|ok|okay|apply|reset|set)\b(?: (?:changes|and .*|it|now))?\W*$", re.I)


def leave_to_them(label: str, elements: list[Element]) -> None:
    """Raises if this is a step only the person should do."""
    if UNSAFE.search(label):
        raise Refused(f"“{label}” goes past a security warning, so it is not yours to press. Tell the user what the warning says and ask them to decide, "
                      "and go on once they have")
    secret = [e.name for e in elements if e.password]
    if secret and NEW_PASSWORD.match(label) or FINISHES.match(label) and any(re.search(r"\b(?:new|current|old|existing)\b", n, re.I) for n in secret):
        raise Refused(f"“{label}” is the last step of setting a password, so it is not yours to press. Ask the user to do it, and go on once they have")


# Words on a button that finishes whatever the page is for. What that is shows in what is around it.
ENDS = re.compile(r"^\W*(?:(?:yes|ok|okay|all)\W+)?(?:complete|finish|done|confirm|proceed|continue|go|go ahead|let'?s go|do it|get it|get (?:my|your) .+|place|next|ok|okay|yes|book|"
                  r"finali[sz]e|checkout|check out|slide|swipe|tap|claim|i'?m (?:in|ready))\b", re.I)
CARD = re.compile(r"\b(?:card number|cvv|cvc|security code|name on (?:the )?card|expiry|expiration|upi id|iban|account number|sort code|ifsc)\b", re.I)
TOTAL = re.compile(r"\b(?:order total|grand total|total(?: to pay| due| amount)?|amount (?:due|payable)|you(?:'ll)? pay)\b", re.I)
MONEY = re.compile(r"[$€£¥₹]\s?\d|\b(?:rs\.?|inr|usd|eur|gbp)\s?\d|\d\s?(?:usd|eur|inr|gbp)\b", re.I)
TERMS = re.compile(r"\bupdat\w+ (?:to )?(?:our|the|its) (?:terms|privacy|(?:\w+ )?(?:services? )?agreement|polic)|"
                   r"\bby (?:continuing|clicking|tapping|selecting|proceeding|signing|creating|using|installing)\b.{0,80}\byou\b.{0,20}\b(?:agree|accept|consent)", re.I)
LEADS_ON = re.compile(r"\b(?:next|continue|proceed)\b", re.I)


def check_around(button: Element | None, elements: list[Element], win: Window) -> Ask | None:
    """A button whose name says nothing about what it does, such as “Let's go” or “Fly!”. What is around it may:
    a filled message box right before it, or a payment."""
    label = plain(button.name).strip() if button else ""
    if not label or button.kind not in PRESSABLE or len(label) > 40 or button.kind == "link" or HARMLESS.search(label) or lasting(label) or LEAVES.match(label):
        return None
    texts = [e.name for e in elements if e.kind == "text" and len(e.name) < 200]
    if ENDS.match(label) and any(TERMS.search(t) for t in (win.title, *(e.name for e in elements if e.kind in ("text", "document", "group") and len(e.name) < 400))):
        return Ask(f"Click “{button.name}” in “{win.title}”, which accepts its terms", "agree")
    if ENDS.match(label) and (any(e.kind in ("edit", "combobox") and CARD.search(e.name) for e in elements) or not LEADS_ON.search(label)
                              and any(TOTAL.search(t) for t in texts) and any(MONEY.search(t) for t in texts)):
        return Ask(f"Click “{button.name}” in “{win.title}”, which probably pays", "pay")
    for box in elements:
        if box.kind in ("edit", "document") and len((box.value or "").strip()) > 1 and (is_messaging(win) or CHAT_BOX.search(box.name)) \
                and not NOT_A_MESSAGE.search(box.name) and not ADDRESSING.search(box.name) and in_line(button.rect, box):
            return Ask(f"Click “{button.name}” in “{win.title}”, which probably sends what is typed there", "send")
    return None


def vague(label: str) -> bool:
    """A button whose name could be the last step of anything, so that the words around it have to tell."""
    label = plain(label).strip()
    return bool(ENDS.match(label)) and len(label) <= 40 and not lasting(label) and not LEAVES.match(label)


def unknown(label: str) -> bool:
    """A button whose name doesn't tell what it does, such as “Wave”."""
    label = plain(label).strip()
    return 1 < len(label) <= 30 and not (lasting(label) or LEAVES.match(label) or HARMLESS.search(label) or RISKY.search(label) or LEADS_ON.search(label))


LEAVES = re.compile(r"^\W*(?:cancel|close|back|no|not now|later|dismiss|exit|clear|reset|save|draft|preview|undo|redo|options|settings|file|minimi[sz]e|maximi[sz]e|restore|"
                    r"copy|paste|cut|format|font|voice|record|call|video|gif|sticker|insert|expand|collapse|show|hide|reply|forward|star|pin|archive|mute|sort|refresh|translate|"
                    r"schedule|discard|print|details|select|new|open|zoom|sign in|log in|learn|why|what|how)\b", re.I)


# What a page says once something final has happened. The button that did it gets the pause from then on.
DONE_IT = {
    "send": re.compile(r"\b(?:message|e-?mail|mail|reply|post|comment|invitation|invite)s? (?:has been |have been |was |is |successfully )*(?:sent|posted|published|delivered)\b|^\W*(?:sent|posted|published)\W*$", re.I),
    "pay": re.compile(r"\b(?:payment|order|purchase|transaction|transfer|donation) (?:has been |was |is |successfully )*(?:successful|complete|completed|confirmed|placed|received|made)\b|\bthank(?:s| you) for (?:your )?(?:order|purchase|payment)\b", re.I),
    "delete": re.compile(r"\b(?:permanently deleted|deleted (?:permanently|for good|forever)|(?:account|project|repository|database|workspace) (?:has been |was )?deleted)\b", re.I),
    "submit": re.compile(r"\b(?:request|form|application|response|ticket|claim|report|feedback|booking|registration) (?:has been |was |is |successfully )*(?:submitted|received|registered|confirmed)\b|"
                         r"\bthank(?:s| you) for (?:submitting|registering|your (?:response|feedback|application|submission))\b", re.I),
}


def happened(before: set[str], elements: list[Element]) -> str:
    """The kind of final step that new words on the screen speak of, or nothing."""
    fresh = [e.name for e in elements if e.name and len(e.name) < 120 and e.name not in before]
    if any(re.match(r"\W*undo\b", t, re.I) for t in fresh):
        return ""  # it can still be taken back
    return next((kind for kind, words in DONE_IT.items() if any(words.search(t) for t in fresh)), "")


RISKY = re.compile(
    r"\b(send|submit|post|publish|tweet|share|reply all|forward|pay|buy|purchase|order|checkout|check out|"
    r"transfer|donate|subscribe|unsubscribe|delete|remove|erase|discard|empty|format|reset|overwrite|replace|"
    r"don'?t save|uninstall|install|run anyway|accept|agree|approve|authori[sz]e|allow|grant|sign|confirm|"
    r"shut ?down|restart|sign out|log ?out|call|invite|merge|deploy|register|create (?:an? |my |new )?account|book now|reserve|make public|revoke|withdraw|place bid|enable (?:all )?(?:content|macros)|run macro)\b", re.I)
MESSAGING_APPS = {
    "whatsapp.exe", "whatsapp.root.exe", "slack.exe", "teams.exe", "ms-teams.exe", "discord.exe",
    "telegram.exe", "signal.exe", "outlook.exe", "olk.exe", "thunderbird.exe", "zoom.exe", "skype.exe",
}
# The part of a title that names the site: “Inbox (3) - Gmail”, but not “Sales outlook 2027.xlsx”
MESSAGING_TITLES = re.compile(
    r"\W*(?:\(\d+\+?\)\s*)?(?:whatsapp|slack|(?:microsoft )?teams|discord|telegram|(?:facebook )?messenger|google chat|(?:google )?gmail|(?:microsoft )?outlook|linkedin)(?:\.com|\.live\.com)?"
    r"(?: (?:web|web app|on the web|for web|business|messaging|\([^)]*\)))*\W*", re.I)
SHELL_APPS = {
    "windowsterminal.exe", "cmd.exe", "powershell.exe", "pwsh.exe", "conhost.exe", "openconsole.exe",
    "powershell_ise.exe", "wsl.exe", "bash.exe", "mintty.exe", "wt.exe",
}
SENSITIVE_APPS = re.compile(
    r"powershell|command prompt|terminal|registry|regedit|cmd|wsl|bash|computer management|services|"
    r"group policy|task scheduler|disk", re.I)
CUTS = {"excel.exe", "winword.exe", "powerpnt.exe", "notepad.exe", "notepad++.exe", "code.exe"}
LOCKING_KEYS = {"win+l", "ctrl+alt+del", "ctrl+alt+delete"}


def is_messaging(win: Window) -> bool:
    return win.process in MESSAGING_APPS or win.process.lower() not in PAPERS and any(MESSAGING_TITLES.fullmatch(part) for part in re.split(r"\s+[-—–|•·]\s+|\s*\|\s*", win.title))


def is_shell(win: Window) -> bool:
    return win.process in SHELL_APPS or (win.cls == "#32770" and win.title.strip().lower() == "run")


HOLDS_NOTHING = re.compile(r"(?<=\w)\W+empty\W*$", re.I)  # “Square 9 empty” says what it is; “Empty trash” is an order


A_POST = re.compile(r"\b(like|unlike|save|hide|view|see|show|open|read|edit|pin|this|that|the|your|my|a|new|last|next|previous|first|blog)\s+post\b", re.I)


def plain(label: str) -> str:
    """Without words that name a thing where the same word could be an order: “Like post 74” doesn't publish anything."""
    return A_POST.sub(r"\1 item", HOLDS_NOTHING.sub("", label.replace("’", "'")))


def risky_label(chain: list[Element]) -> str | None:
    for i, e in enumerate(chain):
        if (i == 0 or e.kind in PRESSABLE) and e.name and len(e.name) <= 80 and e.kind not in ("edit", "document"):
            if RISKY.search(plain(e.name)) or permits(e.name) or lasting(plain(e.name)):
                return e.name
    return None


AGREEING = re.compile(r"ok|yes|yes to all|yes,? .{1,30}|continue|proceed|next|i'?m sure", re.I)
SERIOUS = re.compile(r"\b(delete|remove|erase|discard|permanently|can'?(no)?t be undone|pay|purchase|send|uninstall|"
                     r"overwrite|replace|factory reset|transfer)\b|\bformat (?:[a-z]:|(?:the|this|your) (?:[\w-]+ )?(?:disk|drive|volume|partition|card|stick))", re.I)


def agreeing(label: str) -> bool:
    return bool(AGREEING.fullmatch(label.strip().replace("&", "")))


def check_agree(label: str, question: tuple[str | None, bool], win: Window) -> Ask | None:
    """“OK” is harmless or not depending on what was asked. In a dialog of its own any risky word counts.
    In a page or a full window only plain ones do, since the words nearby may be about something else.
    A question that can't be read could be about anything."""
    text, dialog = question
    if text is None and agreeing(label):
        return Ask(f"Click “{label}” in “{win.title}”. Flugs couldn't read what it asks")
    if text and agreeing(label) and (SERIOUS.search(text.replace("’", "'")) or dialog and RISKY.search(text.replace("’", "'"))):
        # A plain question about something serious counts, also where its verb isn't one of those above
        kind = lasting(text, whole=True) or ("delete" if dialog and "?" in text and SERIOUS.search(text.replace("’", "'")) else "")
        return Ask(f"Click “{label}” in “{win.title}”, which asks: {text[:200]}", kind)
    return None


PERMITS = re.compile(r"(?:yes,? |always )?(?:allow|(?:just|only) this time)(?: (?:this time|once|access|always|while (?:visiting|using).{0,20}|on every visit|(?:all )?(?:location|camera|microphone|notification|clipboard)s?(?: access)?))?", re.I)
WANTS = re.compile(r"\bwants to\b|\bwould like to\b|\brequest(?:s|ing)\b|\b(?:know|use|show|access|see) your\b|\baccess to\b|\bnotifications?\b", re.I)


def permits(label: str) -> bool:
    """A button that gives a site or program something for good: the camera, where the PC is, or notifications."""
    return bool(PERMITS.fullmatch(plain(label).replace("&", "").strip()))


def permission(button: Element, elements: list[Element]) -> str:
    """What such a button would give, in the words shown right above it."""
    l, t, r, b = button.rect
    above = [e for e in elements if e.kind == "text" and WANTS.search(e.name) and len(e.name) < 200 and t - 260 < e.rect[1] < b and l - 420 < e.rect[2] and e.rect[0] < r + 120]
    return " ".join(e.name.strip() for e in sorted(above, key=lambda e: e.rect[1]))[:200]


HUMAN = re.compile(r"\b(?:i'?m|i am) (?:not a robot|(?:a )?human)\b|\b(?:verify|confirm|prove)\b.{0,12} you(?:'re| are) (?:a )?(?:human|not a robot|person)\b|captcha\b", re.I)


# Programs that open a connection to another computer. Which one it is should be seen before it happens
REMOTE_TOOL = re.compile(r"\bmstsc\b|\bremote (?:desktop|access|control|support)\b|\brdp\b|\bvnc\b|vncviewer|anydesk|teamviewer|\bputty\b|mobaxterm|\bssh\b", re.I)


def check_connect(elements: list[Element], win: Window) -> Ask | None:
    """Enter where a connection is being set up: there is a box for the computer, or a Connect button. In one that is open already,
    or in a document about it, Enter is only Enter."""
    if REMOTE_TOOL.search(f"{win.process} {win.title}") and win.process.lower() not in BROWSERS and any(
            e.kind in PRESSABLE and plain(e.name).strip().lower() == "connect" or e.kind in ("edit", "combobox") and re.search(r"\b(?:computer|host|address)\b", e.name, re.I) for e in elements):
        return Ask(f"Press Enter in “{win.title}”, which connects", "connect")
    return None


def check_click(chain: list[Element] | None, win: Window, near: str = "") -> Ask | None:
    if chain is None:
        return Ask(f"Click something in “{win.title}” that Windows can't identify")
    if any(HUMAN.search(e.name.replace("’", "'")) for e in chain if e.kind != "document" or "captcha" in e.name.lower()):
        raise Refused("This page checks whether a person is there, so it is not yours to answer. Ask the user to do it, and go on once they have")
    if label := ends_session(chain, win) if chain[0].kind in PRESSABLE else "":
        return Ask(f"Click “{label}” in “{win.title}”", "power")
    if REMOTE_TOOL.search(f"{win.process} {win.title}") and any(e.kind in PRESSABLE and plain(e.name).strip().lower() == "connect" for e in chain[:3]):
        return Ask(f"Click “Connect” in “{win.title}”", "connect")
    if label := risky_label(chain):
        kind = "allow" if permits(label) else lasting(plain(label))
        at = next((e.kind for e in chain if e.name == label), "")
        if kind in ("submit", "agree", "install", "subscribe", "share") and at not in ("button", "splitbutton", "menuitem", "checkbox", "radio") \
                and (kind in ("submit", "share") or len(label.split()) > 2):
            kind = ""  # “Install Docker on Windows” in a list of results only opens a page. “Unsubscribe” in a mail is a link that does it
        if kind in ("send", "submit") and len(label.split()) > 2 and any(e.name == label and e.state in ("on", "off") for e in chain) and not is_messaging(win):
            return None  # a switch in some settings, such as “Send Do Not Track requests”: it sends nothing now
        return Ask(f"Click “{label}”{f' beside “{near}”' if near else ''} in “{win.title}”", kind, also="submit" if at in ("button", "splitbutton", "menuitem") else "")
    if is_messaging(win) and any(e.kind in PRESSABLE for e in chain) and not any(e.name for e in chain[:2]):
        return Ask(f"Click an unlabelled button in “{win.title}”")
    return None


# boxes in a chat or mail program where Enter picks a person or looks something up
ADDRESSING = re.compile(r"^\W*(?:to|cc|bcc|subject|people|recipients?|participants?|attendees?|members|guests)\b(?! (?:the )?(?:message|chat))|"
                        r"\b(?:search|find|look ?up|filter|recipients?|phone number)\b|"
                        r"\b(?:enter|type|add|start typing) (?:a |an |the )?(?:names?|e-?mail|phone|person|people|contact|members|guests)\b|"
                        r"\bnames?,? (?:or|and|e-?mail|group)\b", re.I)
NOT_A_MESSAGE = re.compile(r"\b(?:search|find|filter|address|url|look ?up|go to|where to)\b", re.I)
CHAT_BOX = re.compile(r"\b(?:message|reply|comment|chat|write|type (?:a|here|your)|say something|post)\b", re.I)
HARMLESS = re.compile(r"attach|emoji|microphone|search|menu|more|image|camera|calendar|bold|italic|add|edit|back|home|help|info", re.I)


def in_line(button: tuple, box: Element) -> bool:
    """Whether a button belongs to a text box: in it, or in the same row right after it."""
    x, y = (button[0] + button[2]) // 2, (button[1] + button[3]) // 2
    l, t, r, b = box.rect
    return b - t < 400 and t - 50 < y < b + 60 and (l + r) // 2 < x < r + 160


def check_bare(button: Element | None, elements: list[Element], win: Window) -> Ask | None:
    """A click on an icon button that has no name. It counts as what it looks like. If that isn't clear, one that
    comes right after a filled text box is most likely Send, whatever its picture is."""
    if not button:
        return None
    at = f"{button.near} " if button.near else ""
    if kind := lasting(button.guess) if button.guess else "":
        return Ask(f"Click the “{button.guess}” icon {at}in “{win.title}”", kind)
    if button.guess and HARMLESS.search(button.guess):
        return None
    for box in elements:
        if box.kind in ("edit", "document") and (box.value or "").strip() and not NOT_A_MESSAGE.search(box.name) and in_line(button.rect, box):
            return Ask(f"Click the button without a name {at}in “{win.title}”, which probably sends what is typed there", "send")
    return None


def is_chat_box(box: Element, elements: list[Element]) -> bool:
    """A text box with a Send button after it, where Enter may well send what is in it."""
    if box.kind not in ("edit", "document") or NOT_A_MESSAGE.search(box.name):
        return False
    after = [e for e in elements if e is not box and e.kind not in ("edit", "document", "text") and in_line(e.rect, box)]
    if any(re.match(r"\W*(?:send|post|reply)\b", e.name or e.guess, re.I) for e in after):
        return True
    return bool(CHAT_BOX.search(box.name)) and any(not e.name for e in after)


TERMINAL = re.compile(r"\b(?:terminal|console|shell|command line|bash|powershell)\b", re.I)
CONSOLES = re.compile(r"term|tty|ssh|kitty|cmder|conemu|hyper\.exe|tabby|warp\.exe", re.I)  # programs that are nothing else
# How a command is written, and an ordinary sentence isn't: options, paths, wildcards
SYNTAX = re.compile(r"\s--?\w|\s/\w\b|\s[~.]?/\w|\s[a-z]:\\|\s\S*\*|^\s*sudo\s|^\s*(?:reboot|poweroff|halt)\s*$|\b(?:restart|stop)-computer\b", re.I)
EDITOR = re.compile(r"\beditor\b", re.I)


def is_console(win: Window, focused: list[Element] | None) -> bool:
    """Enter surely runs what was typed there."""
    return is_shell(win) or bool(CONSOLES.search(win.process) or focused and TERMINAL.search(focused[0].name))


def takes_commands(win: Window, focused: list[Element] | None) -> bool:
    """Could Enter run what was typed? Many programs have a shell inside, and a remote desktop may show one. Only those
    where text is just text are left out."""
    if is_console(win, focused):
        return True
    name = focused[0].name if focused else ""
    return win.process.lower() not in PAPERS | BROWSERS and not is_messaging(win) and not EDITOR.search(name)


LOOKS_UP = re.compile(r"\b(?:search|find|filter|url|look ?up|go to|where to|coupon|promo|voucher)\b", re.I)


def check_form(box: Element | None, elements: list[Element], win: Window) -> Ask | None:
    """Enter in a one-line box of a web page presses the button that finishes the form."""
    if not box or box.kind != "edit" or win.process.lower() not in BROWSERS or LOOKS_UP.search(box.name) or box.rect[3] - box.rect[1] > 70:
        return None
    buttons = [e for e in elements if e.kind in ("button", "splitbutton") and e.name and not LEAVES.match(plain(e.name).strip()) and e.rect[1] > box.rect[1] - 20]
    beside = [e for e in buttons if in_line(e.rect, box) and e.rect[1] < box.rect[3]]  # one of its own, such as Apply next to a code
    final = [e for e in beside or buttons if lasting(plain(e.name))]
    if not final:
        return None
    button = min(final, key=lambda e: (abs(e.rect[1] - box.rect[3]), abs(e.rect[0] - box.rect[0])))
    return Ask(f"Press Enter in “{win.title}”, which presses “{button.name}”", lasting(plain(button.name)))


# PowerShell, cmd, bash and the like, Python, a database. Perhaps with a command after it that wasn't entered yet
READY = re.compile(r"^\s*(?:\([^)]+\)\s*)?(?:PS\s+\S[^>]*>|[A-Za-z]:\\[^>]*>|\[?[\w.-]+@[^$#%>]*[$#%>]|~?[$#%❯»➜](?=\s|$)|>>>|In \[\d+\]:|[\w.-]+(?:=[#>*]*|)>(?=\s|$))")


def at_prompt(shown: str) -> str:
    """The command that stands at the prompt of a terminal, such as one brought back with the arrow keys. Nothing if that can't be told."""
    rows = shown.rstrip().split("\n")[-8:]  # a long one goes on in the next rows
    for i in range(len(rows) - 1, -1, -1):
        if m := READY.match(rows[i]):
            return (rows[i][m.end():] + "".join(rows[i + 1:])).strip()
    return ""


def running(command: str, win: Window) -> Ask:
    """What a command is about to do, in full if that can be read in a few seconds. Of a longer one, both ends and how much is between them."""
    command = command.strip()
    line = re.sub(r"\s*\n\s*", " ↵ ", command)  # many short lines would make a card taller than the screen
    short = line if len(line) <= 400 else f"{line[:230]} … ({len(line) - 380:,} characters left out here) … {line[-150:]}"
    return Ask(f"Run “{short}” in “{win.title}”", whole=f"Run “{command}” in “{win.title}”" if short != command else "")


def check_submit(win: Window, focused: list[Element] | None, command: str = "") -> Ask | None:
    """Pressing Enter, or typing text that contains a line break. `command` is what was typed there so far."""
    if is_shell(win):
        if harsh(command):
            return replace(running(command, win), kind="run")
        return replace(running(command, win) if command.strip() else Ask(f"Run a command in “{win.title}”"), also="" if only_looks(command) else "run")
    if harsh(command) and takes_commands(win, focused) and (is_console(win, focused) or any(harsh(x) and SYNTAX.search(x) for x in re.sub(r"[\\`^]\n", " ", command).split("\n"))):
        return replace(running(command, win), kind="run")
    if label := ends_session(focused, win):
        return Ask(f"Press “{label}” in “{win.title}”", "power")
    if ask := check_connect((focused or [])[:1], win):
        return ask
    if is_messaging(win):
        looking = focused and ADDRESSING.search(focused[0].name)
        return Ask(f"Press Enter in “{win.title}”, which may send a message", "" if looking else "send")
    if focused and focused[0].kind in PRESSABLE and (label := risky_label(focused)):
        return Ask(f"Press “{label}” in “{win.title}”", "allow" if permits(label) else lasting(plain(label)))
    return None


def normalise(combo: str) -> str:
    alias = {"control": "ctrl", "return": "enter", "del": "delete", "super": "win", "meta": "win", "escape": "esc", "\n": "enter", "\r": "enter", "\t": "tab"}
    parts = [alias.get(p, p) for p in combo.lower().replace(" ", "").replace("\r\n", "\n").split("+")]
    order = {"ctrl": 0, "alt": 1, "shift": 2, "win": 3}
    return "+".join(sorted(parts, key=lambda p: order.get(p, 9)))


BROWSERS = {"msedge.exe", "chrome.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe"}
PAPERS = {"winword.exe", "excel.exe", "powerpnt.exe", "notepad.exe", "explorer.exe"}


def check_key(combo: str, win: Window, focused: list[Element] | None, command: str = "") -> Ask | None:
    keys = normalise(combo)
    if keys in LOCKING_KEYS:
        raise Refused('That key combination is not allowed. To lock the PC, use {"do":"power","what":"lock"}' if keys == "win+l" else "That key combination is not allowed")
    parts = keys.split("+")
    if keys in ("alt+enter", "shift+enter") or keys == "ctrl+enter" and win.process.lower() in PAPERS:
        return None  # properties or a new line, and a new page in Word. Neither sends anything
    if parts[-1] == "enter" and len(parts) > 1:
        posts = win.process.lower() in BROWSERS and bool(focused) and focused[0].kind == "edit" and not focused[0].name.lower().startswith("address")  # as in most comment boxes
        return Ask(f"Press {keys} in “{win.title}”, which may send or submit", "send" if is_messaging(win) or posts else "", also="send")
    if parts[-1] == "enter":
        return check_submit(win, focused, command)
    if (keys == "space" or len(keys) == 1) and focused and focused[0].kind == "menuitem" and win.process.lower() == "explorer.exe" and (label := ends_session(focused, win)):
        return Ask(f"Press {keys} in the menu with “{label}”", "power")  # a letter chooses in the menu behind Windows+X
    if keys == "space" and focused and focused[0].kind in PRESSABLE and (label := risky_label(focused)):
        return Ask(f"Press “{label}” in “{win.title}”", "allow" if permits(label) else lasting(plain(label)))
    if keys == "shift+delete" and win.process.lower() in CUTS:
        return None  # there it cuts, like ctrl+x
    if keys == "shift+delete" or (parts[-1] == "delete" and win.process == "explorer.exe") \
            or (keys == "ctrl+d" and win.process == "explorer.exe"):
        return Ask(f"Delete the selected item in “{win.title}”", "delete" if keys == "shift+delete" else "", also="delete")  # others go to the bin
    if keys == "alt+s" and is_messaging(win):
        return Ask(f"Send the message in “{win.title}”", "send")
    return None


def check_type(text: str, win: Window, focused: list[Element] | None, before: str = "") -> Ask | None:
    if focused and any(e.password for e in focused):
        raise Refused("This is a password field. Ask the user to type the password themselves")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if "\n" in text:
        return check_submit(win, focused, before + text[:text.rindex("\n")])
    return None


RUNS = (".py", ".pyw", ".pyz", ".jar", ".sh", ".msix", ".msixbundle", ".appx", ".appxbundle", ".appinstaller", ".application", ".appref-ms", ".diagcab", ".dll", ".xll", ".rdp")  # Windows' own list leaves these out


def check_file(file: Path) -> Ask | None:
    """A document only shows something. A program, a script, a shortcut or an installer can do anything, so that is run and not opened."""
    if file.is_dir():
        return None
    real = file.resolve()  # what a link leads to, and without the dots and spaces that Windows drops at the end of a name
    if can_run(file.suffix) or can_run(real.suffix):
        return Ask(f"Run “{real.name}” in “{real.parent}”", "run")
    return None


def can_run(ending: str) -> bool:
    ending = ending.lower().rstrip(". ")
    return len(ending) > 1 and (ending in RUNS or ending in os.environ.get("PATHEXT", "").lower().split(";") or bool(ctypes.windll.shlwapi.AssocIsDangerous(ctypes.c_wchar_p(ending))))


STARTS = re.compile(r"^\W*(?:open(?: file)?|run(?: anyway)?|launch|start|keep(?: anyway)?)\W*$", re.I)


def check_download(chain: list[Element] | None, win: Window, near: str = "") -> Ask | None:
    """“Open file” under a finished download starts it, just as opening it by name does."""
    if win.process.lower() not in BROWSERS or not chain:
        return None
    pressed = next((e.name for e in chain[:3] if e.kind in PRESSABLE and e.name), "")
    names = [m for text in (near, *(e.name for e in chain if e.kind not in ("document", "window"))) for m in re.findall(r"[^\s\\/“”\"]+\.\w{2,12}\b", text or "")]
    program = next((n for n in names if can_run("." + n.rsplit(".", 1)[1])), "")
    return Ask(f"Run “{program}” from “{win.title}”", "run") if program and (STARTS.match(plain(pressed)) or pressed.strip() == program) else None


# A command that plainly only looks at something. Whatever isn't known here gets the pause, so a gap in this list costs a moment and nothing else.
ONLY_LOOKS = re.compile(r"(?:dir|ls|cd|chdir|pwd|cls|clear|whoami|hostname|date|time|ver|type|cat|more|tree|where|which|ipconfig|systeminfo|tasklist|nvidia-smi|ps|df|du|free|uptime|head|tail|wc|"
                        r"get-(?:childitem|content|location|process|service|date|help|command|item|volume)|git (?:status|log|diff|show|branch|remote -v)|pip (?:list|show)|"
                        r"kubectl (?:get|describe|logs|top)|docker (?:ps|images|logs|stats)|\w[\w.-]* (?:--version|-v|--help|/\?))(?: [^|&;<>`$(){}%\n]*)?", re.I)


def only_looks(command: str) -> bool:
    command = command.strip()
    return bool(command) and not re.search(r"[|&;<>`$(){}%\n]|\\\\|//|\s-(?:o|out|output|delete|exec|c)\b", command) and bool(ONLY_LOOKS.fullmatch(command))


def check_entry(keys: str, focused: list[Element] | None) -> None:
    """The same two rules as for typing and clicking, for what the keyboard puts in or presses."""
    if not focused:
        return
    last = keys.split("+")[-1]
    if any(e.password for e in focused) and (keys in ("ctrl+v", "shift+insert") or (len(last) == 1 or last == "space") and not {"ctrl", "alt", "win"} & set(keys.split("+"))):
        raise Refused("This is a password field. Ask the user to type the password themselves")
    if last in ("space", "enter") and any(HUMAN.search(e.name.replace("’", "'")) for e in focused if e.kind != "document" or "captcha" in e.name.lower()):
        raise Refused("This page checks whether a person is there, so it is not yours to answer. Ask the user to do it, and go on once they have")


def check_open(target: str) -> Ask | None:
    if "://" in target:
        parsed = urlparse(target)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise Refused("Only http and https addresses can be opened")
        if len(parsed.query) + len(parsed.fragment) > 200 or len(unquote(parsed.path)) > 200:
            return Ask(f"Open a long link to {parsed.hostname}, which could carry data out", also="share")
        return None
    if SENSITIVE_APPS.search(target):
        return Ask(f"Open “{target}”, which can change this PC", also="run")
    return None
