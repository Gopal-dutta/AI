"""Incident / authority record taxonomy and pending status facts. Pure, deterministic.

What KIND of incident record a page is, from its own structure and authority markers in
any Indian script -- never from an English heading alone, never from a file name:

  POLICE: FIR, NCR, GD, DD, DDR, POLICE_REPORT, STATEMENT_BEFORE_POLICE (a declaration /
  statement recorded in person before a police officer), APPLICATION_TO_POLICE (a letter /
  application addressed TO the police), POLICE_INTIMATION, POLICE_OTHER_OFFICIAL_RECORD
  (police authority established, subtype not) ;
  FIRE SERVICE: FIRE_BRIGADE_INTIMATION, FIRE_BRIGADE_ATTENDANCE, FIRE_BRIGADE_REPORT ;
  OTHER_AUTHORITY_RECORD ; NONE.

Rules that keep the direction right:
* an application / representation TO the police is never an FIR or a police record;
* a statement recorded BEFORE the police is the declarant's account, never a police
  observation (`observation_by_authority` False);
* a registered record (FIR / NCR / GD / DD / DDR) needs its own record marker; an
  application requesting one stays an application;
* police authority without a determinable subtype is POLICE_OTHER_OFFICIAL_RECORD with
  review -- the evidence is kept, never dropped for want of a subtype.

`status_facts` reads pending technical / authority status facts (samples collected, a
laboratory / forensic / police / fire brigade / OEM report awaited, an inspection pending)
from any passage, independent of the reliability of other fields of the same document.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Tuple

from backend.rag.evidence_normalize import ascii_digits, dates_written

# police authority, multilingual (English, Devanagari, Gujarati, Bengali, Gurmukhi, Tamil,
# Telugu, Kannada, Malayalam, Odia)
POLICE_WORD = (r"\bpolice\b|\bthana\b|\bkotwali\b|\bP\.?\s?S\.?(?=\s*[:\-]|\s+[A-Z])|"
               r"पुलिस|पोलीस|थाना|ठाणे|પોલીસ|থানা|পুলিশ|ਪੁਲਿਸ|ਥਾਣਾ|காவல்|போலீஸ்|"
               r"పోలీస్|ಪೊಲೀಸ್|പോലീസ്|ପୋଲିସ")
POLICE_OFFICER = (r"\b(?:S\.?H\.?O|A\.?S\.?I|S\.?I|P\.?S\.?I|P\.?I|I\.?O|"
                  r"station\s+house\s+officer|sub[\s-]?inspector|inspector\s+of\s+police|police\s+inspector|"
                  r"head\s+constable|constable|investigating\s+officer|officer[\s-]in[\s-]charge)\b|"
                  r"ए\.?\s?एस\.?\s?आई|उप\s*निरीक्षक|निरीक्षक|थानाध्यक्ष|थाना\s*प्रभारी|हवलदार|"
                  r"એ\.?\s?એસ\.?\s?આઇ|પો\.?\s?સ\.?\s?ઇ|પો\.?\s?ઇન્સ|ઇન્સ્પેક્ટર|હેડ\s*કોન્સ્ટેબલ|"
                  r"পরিদর্শক|ইন্সপেক্টর|ਇੰਸਪੈਕਟਰ|ஆய்வாளர்|ఇన్స్పెక్టర్|ಇನ್ಸ್ಪೆಕ್ಟರ್|ഇൻസ്പെക്ടർ")
STATION = (r"\bpolice\s+station\b|\bP\.?\s?S\.?\s*[:\-]|\bthana\b|पुलिस\s*स्टेशन|पोलीस\s*स्टेशन|"
           r"थाना|पोलीस\s*ठाणे|પોલીસ\s*સ્ટેશન|পুলিশ\s*স্টেশন|থানা|ਥਾਣਾ|காவல்\s*நிலையம்|పోలీస్\s*స్టేషన్|"
           r"ಪೊಲೀಸ್\s*ಠಾಣೆ|പോലീസ്\s*സ്റ്റേഷൻ")
FIR = (r"\bF\.?\s?I\.?\s?R\.?(?![a-z])|\bfirst\s+information\s+report|प्राथमिकी|प्रथम\s*सूचना\s*रिपोर्ट|"
       r"એફ\.?\s?આઇ\.?\s?આર|પ્રથમ\s*માહિતી\s*અહેવાલ|এফআইআর|ਐਫ\.?ਆਈ\.?ਆਰ")
NCR = r"\bN\.?\s?C\.?\s?R\.?(?![a-z])|\bnon[\s-]?cogni[sz]able|असंज्ञेय|અદખલપાત્ર"
GD = r"\bG\.?\s?D\.?\s*(?:entry|no\.?|number)|\bgeneral\s+diary|सामान्य\s*दैनिकी|જનરલ\s*ડાયરી"
DDR = r"\bD\.?\s?D\.?\s?R\b|\bdaily\s+diary\s+report"
DD = r"\bD\.?\s?D\.?\s*(?:entry|no\.?|number)|\bdaily\s+diary|रोजनामचा|રોજનીશી"
REGISTERED = r"\b(?:registered|lodged)\b|\b(?:crime|case)\s+(?:no|number)\b|\bu/s\b|\bunder\s+sections?\s+\d|दर्ज|ગુનો\s*નોંધ"
# an application / representation TO an authority
APPLICANT = (r"\bapplica(?:nt|tion)\b|\bpetitioner\b|\brepresentation\b|\bcomplainant\b|\brequest\b|"
             r"आवेदक|आवेदन|प्रार्थी|प्रार्थना\s*पत्र|अर्जदार|अर्जी|તક્રારી|અરજદાર|અરજી|આવેદન|"
             r"আবেদন|ਬਿਨੈਕਾਰ|ਅਰਜ਼ੀ|விண்ணப்ப|దరఖాస్తు|ಅರ್ಜಿ|അപേക്ഷ")
ADDRESSEE = (r"(?m)^\W{0,4}(?:to\b|dear\s+sir|respected\s+sir|the\s+(?:station\s+house\s+officer|sho|"
             r"inspector)|प्रति|सेवा\s*में|श्रीमान|પ્રતિ|પ્રતિશ્રી|શ્રીમાન|প্রতি|ਸੇਵਾ\s*ਵਿਖੇ|பெறுநர்|"
             r"గౌరవనీయులైన|ಗೆ,|സ്വീകർത്താവ്)")
# a statement / declaration recorded IN PERSON before the officer
DECLARATION = (r"\bstatement\b|\bdeclaration\b|\bdeposition\b|\bbayan\b|बयान|जाहिर|घोषणा|"
               r"જાહેરાત|જાહેર\s*કરી|નિવેદન|બયાન|জবানবন্দি|বিবৃতি|ਬਿਆਨ|வாக்குமூலம்|వాంగ్మూలం|ಹೇಳಿಕೆ|മൊഴി")
IN_PERSON = (r"\bbefore\s+me\b|\bin\s+(?:my|the)\s+presence\b|\brecorded\s+(?:by|before)\b|\bin\s+person\b|"
             r"\bsworn\b|रूबरू|समक्ष|મારી\s*સમક્ષ|રૂબરૂ|সম্মুখে|ਸਾਹਮਣੇ|முன்னிலையில்|సమక్షంలో|ಸಮಕ್ಷಮ|മുമ്പാകെ")
POLICE_REPORT = (r"\b(?:police|investigation|enquiry|inquiry|spot|final)\s+report\b|\bpanchnama\b|\bpanchanama\b|"
                 r"पंचनामा|जांच\s*रिपोर्ट|પંચનામું|પંચનામા|તપાસ\s*અહેવાલ")
SEAL = r"\bseal\b|\bstamp\b|\bsd\s*/|सत्यमेव|સત્યમેવ|सत्यमेव\s*जयते|सत्यमेव\s*प्रथम|सत्यमेव|मोहर|મહોર"
FIRE_SERVICE = (r"\bfire\s*(?:brigade|service|services|station|tenders?|engines?|officer|department|call)\b|"
                r"\bfire\s*(?:&|and)\s*emergency\b|\b101\b|अग्निशमन|दमकल|फायर\s*ब्रिगेड|ફાયર\s*બ્રિગેડ|ફાયર\s*બ્રીગેડ|"
                r"અગ્નિશમન|দমকল|ਫਾਇਰ\s*ਬ੍ਰਿਗੇਡ|தீயணைப்பு|అగ్నిమాపక|ಅಗ್ನಿಶಾಮಕ|അഗ്നിരക്ഷ")
FIRE_REPORT = (r"\bfire\s+(?:report|certificate|occurrence\s+report|incident\s+report|call\s+(?:no|number|slip))\b|"
               r"\b(?:attendance|occurrence)\s+(?:certificate|report)\b|\bthis\s+is\s+to\s+certify\b|"
               r"\b(?:station|chief|divisional|assistant)\s+fire\s+officer\b")
FIRE_ATTEND = (r"\b(?:attended|reached|arrived|rushed|extinguished|doused|brought\s+under\s+control|tenders?\s+"
               r"(?:were|was)\s+(?:sent|deployed|pressed))\b|કાબુ|આવી\s*ગયેલ|बुझा|काबू")
FIRE_INTIMATE = r"\b(?:informed|intimated|called|telephoned|phoned|dialled|dialed|reported\s+to)\b|\b101\b|ફોન|फोन"
OTHER_AUTHORITY = (r"\b(?:tehsildar|tahsildar|patwari|talathi|lekhpal|sarpanch|gram\s+panchayat|municipal\w*|"
                   r"electrical\s+inspector|factory\s+inspector|revenue\s+officer|collector)\b|तहसीलदार|पटवारी|"
                   r"तलाठी|ग्राम\s*पंचायत|તલાટી|મામલતદાર|ગ્રામ\s*પંચાયત")

POLICE_KINDS = ("FIR", "NCR", "GD", "DD", "DDR", "POLICE_REPORT", "STATEMENT_BEFORE_POLICE",
                "APPLICATION_TO_POLICE", "POLICE_INTIMATION", "POLICE_OTHER_OFFICIAL_RECORD")
FIRE_KINDS = ("FIRE_BRIGADE_INTIMATION", "FIRE_BRIGADE_ATTENDANCE", "FIRE_BRIGADE_REPORT")
LABELS = {
    "FIR": "First Information Report", "NCR": "Non-Cognizable Report", "GD": "General Diary entry",
    "DD": "Daily Diary entry", "DDR": "Daily Diary Report", "POLICE_REPORT": "Police report",
    "STATEMENT_BEFORE_POLICE": "Declaration recorded before Police",
    "APPLICATION_TO_POLICE": "Application to Police", "POLICE_INTIMATION": "Police intimation",
    "POLICE_OTHER_OFFICIAL_RECORD": "Police record (type to be confirmed)",
    "FIRE_BRIGADE_INTIMATION": "Fire brigade intimation", "FIRE_BRIGADE_ATTENDANCE": "Fire brigade attendance record",
    "FIRE_BRIGADE_REPORT": "Fire brigade report", "OTHER_AUTHORITY_RECORD": "Local / other authority record",
    "APPLICATION_TO_AUTHORITY": "Application addressed to an authority (addressee to be confirmed)",
}


def _rx(p: str) -> "re.Pattern":
    return re.compile(p, re.I)


_R = {k: _rx(v) for k, v in dict(police=POLICE_WORD, officer=POLICE_OFFICER, station=STATION, fir=FIR, ncr=NCR,
                                gd=GD, ddr=DDR, dd=DD, registered=REGISTERED, applicant=APPLICANT,
                                addressee=ADDRESSEE, declaration=DECLARATION, in_person=IN_PERSON,
                                report=POLICE_REPORT, seal=SEAL, fire=FIRE_SERVICE, fire_report=FIRE_REPORT,
                                fire_attend=FIRE_ATTEND, fire_intimate=FIRE_INTIMATE,
                                other=OTHER_AUTHORITY).items()}
_REQUEST_FIR = _rx(r"\b(?:appl(?:y|ied|ication)|request(?:ed|ing)?|seek(?:ing)?|pray(?:ed|er)?)\b[^.\n]{0,80}?"
                   r"(?:\bF\.?\s?I\.?\s?R\b|\bregist(?:er|ration)\b)|\bto\s+(?:lodge|register|file)\s+(?:an?\s+)?F\.?\s?I\.?\s?R")
_LISTED = _rx(r"\bcopy\s+of\b|\benclos(?:ed|ure|ures)\b|\blist\s+of\s+documents\b|\bdocuments?\s+(?:required|"
              r"requested|to\s+be\s+collected|awaited|collected)\b|\b(?:yes|no)\s*/\s*(?:yes|no)\b|\(\s*yes\s*/\s*no\s*\)")


def classify_record(text: Any, english: Any = "") -> Dict[str, Any]:
    """{kind, authority, label, observation_by_authority, review, signals, dates} for ONE page /
    document. `english`: an English translation of the same text, read alongside (markers in
    either count; the original's script is never required to be English)."""
    raw = ascii_digits(str(text or "")) + "\n" + str(english or "")
    head = "\n".join([ln for ln in raw.split("\n") if ln.strip()][:8])
    tail = "\n".join([ln for ln in raw.split("\n") if ln.strip()][-14:])
    has = {k: bool(r.search(raw)) for k, r in _R.items()}
    sig = sorted(k for k, v in has.items() if v)
    dates = ["%02d-%02d-%d" % (d, m, y) for d, m, y, _ in dates_written(raw)]
    out = {"kind": "NONE", "authority": "", "label": "", "observation_by_authority": False,
           "review": False, "signals": sig, "dates": list(dict.fromkeys(dates))}
    # a page that only LISTS / asks for the record (a mail's document list, a form's yes/no) is none
    if _LISTED.search(raw) and not (has["officer"] and has["station"]):
        return out
    police = has["police"] or has["station"] or (has["officer"] and has["station"])
    signed_by_police = bool(_R["officer"].search(tail) and (_R["station"].search(tail) or _R["police"].search(tail)))
    addressed = bool(_R["addressee"].search(head)) and bool(_R["police"].search(head) or _R["station"].search(head)
                                                         or _R["officer"].search(head))
    if police:
        out["authority"] = "police"
        if has["fir"] and not _REQUEST_FIR.search(raw) and (has["registered"] or signed_by_police
                                                             or re.search(r"F\.?\s?I\.?\s?R\.?\s*(?:no|number)", raw, re.I)):
            kind = "FIR"
        elif has["ncr"]:
            kind = "NCR"
        elif has["ddr"]:
            kind = "DDR"
        elif has["gd"]:
            kind = "GD"
        elif has["dd"]:
            kind = "DD"
        elif has["declaration"] and has["in_person"] and signed_by_police:
            kind = "STATEMENT_BEFORE_POLICE"
        elif addressed or (has["applicant"] and not signed_by_police):
            kind = "APPLICATION_TO_POLICE"
        elif has["report"] and signed_by_police:
            kind = "POLICE_REPORT"
        elif signed_by_police or (has["seal"] and has["station"]):
            kind = "POLICE_OTHER_OFFICIAL_RECORD"
            out["review"] = True
        elif has["fire_intimate"] and re.search(r"(?:informed|intimated|reported\s+to|called)\s+(?:the\s+)?police", raw, re.I):
            kind = "POLICE_INTIMATION"
        else:
            kind = "NONE"
            out["authority"] = ""
        out["kind"] = kind
        out["observation_by_authority"] = kind in ("FIR", "NCR", "GD", "DD", "DDR", "POLICE_REPORT",
                                                    "POLICE_OTHER_OFFICIAL_RECORD") and signed_by_police
        if kind == "FIR" and not signed_by_police and not has["registered"]:
            out["review"] = True
    if out["kind"] == "NONE" and has["applicant"] and _R["addressee"].search(head):
        # a letter / application from a party addressed to an authority the text does not name
        # legibly: the applicant's account, never the authority's record (review the addressee)
        out.update(kind="APPLICATION_TO_AUTHORITY", authority="unresolved", review=True)
    if out["kind"] == "NONE" and has["fire"]:
        if has["fire_report"] and not _rx(r"\bawaited|pending|requested|to\s+be\s+(?:collected|obtained)").search(raw):
            out.update(kind="FIRE_BRIGADE_REPORT", authority="fire_service", observation_by_authority=True)
        elif re.search(r"\b(?:fire\s*(?:brigade|tenders?|service)\w*)\b[^.\n]{0,60}" + FIRE_ATTEND, raw, re.I) or \
                re.search(FIRE_ATTEND + r"[^.\n]{0,60}\bfire\s*(?:brigade|tenders?)", raw, re.I):
            out.update(kind="FIRE_BRIGADE_ATTENDANCE", authority="fire_service")
        elif has["fire_intimate"]:
            out.update(kind="FIRE_BRIGADE_INTIMATION", authority="fire_service")
    # another authority's record: its name at the page HEAD (a letterhead / office line) or with a
    # seal in the signature block -- never a party's first-person account that mentions the office
    first_person = len(re.findall(r"(?<![A-Za-z])I(?![A-Za-z])|\b(?:my|we|our)\b|मैं|मैंने|हम|आम्ही|आमच्या|હું|અમે|আমি",
                                  raw, re.I))
    if out["kind"] == "NONE" and has["other"] and first_person < 2 and (
            _R["other"].search(head) or (has["seal"] and _R["other"].search(tail))):
        out.update(kind="OTHER_AUTHORITY_RECORD", authority="other", review=True)
    out["label"] = LABELS.get(out["kind"], "")
    return out


# ── pending status facts ──────────────────────────────────────────────────
_STATUS_RULES = (
    ("SAMPLE_COLLECTED", r"\b(?:samples?|specimens?|debris|residues?)\b[^.\n]{0,60}\b(?:collected|taken|lifted|drawn|sent)\b|"
                         r"\b(?:collected|took|lifted|drew)\b[^.\n]{0,40}\bsamples?\b"),
    ("FORENSIC_REPORT_AWAITED", r"\b(?:F\.?S\.?L\.?|forensic|laboratory|lab)\b[^.\n]{0,80}\b(?:awaited|pending|subject\s+to|"
                                r"yet\s+to|waiting|to\s+be\s+(?:received|issued))\b|\b(?:awaiting|waiting\s+for|subject\s+to)\b"
                                r"[^.\n]{0,40}\b(?:F\.?S\.?L\.?|forensic|laborator\w*|lab)\b"),
    ("POLICE_REPORT_AWAITED", r"\b(?:police|F\.?I\.?R\.?|panchnama|panchanama)\b[^.\n]{0,60}\b(?:awaited|pending|yet\s+to)\b"),
    ("FIRE_BRIGADE_REPORT_AWAITED", r"\bfire\s*(?:brigade|service|station)\b[^.\n]{0,60}\b(?:report|certificate)\b[^.\n]{0,40}"
                                    r"\b(?:awaited|pending|yet\s+to)\b"),
    ("OEM_INSPECTION_PENDING", r"\b(?:OEM|manufacturer|service\s+engineer|technician)\b[^.\n]{0,60}\b(?:inspection|visit|"
                               r"report)\b[^.\n]{0,40}\b(?:awaited|pending|yet\s+to|scheduled)\b"),
    ("LAB_RESULT_PENDING", r"\b(?:test|testing|analysis)\s+(?:report|results?)\b[^.\n]{0,40}\b(?:awaited|pending|yet\s+to)\b"),
)
_STATUS_RX = tuple((k, re.compile(p, re.I)) for k, p in _STATUS_RULES)


def status_facts(passages: Iterable[Tuple[str, Any, str]]) -> List[Dict[str, Any]]:
    """[{kind, document, page, excerpt}] -- each pending / technical status fact a passage
    states, wherever it stands; every fact keeps its own source location."""
    out, seen = [], set()
    for doc, page, text in passages or ():
        t = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", str(text or "")))
        for kind, rx in _STATUS_RX:
            for m in rx.finditer(t):
                key = (kind, doc)
                if key in seen:
                    continue
                seen.add(key)
                a = max(t.rfind(". ", 0, m.start()) + 2, m.start() - 160, 0)
                b = t.find(".", m.end())
                b = min(b + 1 if b > 0 else len(t), m.end() + 160)
                out.append({"kind": kind, "document": doc, "page": page, "excerpt": t[a:b].strip()})
    return out


# generic institution TYPES (never a person's or a place's proper name)
INSTITUTION_TYPES = re.compile(
    r"^(?:the\s+)?(?:forensic\s+science\s+laborator(?:y|ies)|fire\s+(?:brigade|service|station|department)|"
    r"police\s+station|electrical\s+inspector(?:ate)?|factory\s+inspector|state\s+forensic\s+laboratory|"
    r"regional\s+forensic\s+laboratory|municipal\s+corporation|fire\s+and\s+emergency\s+services?)$", re.I)


if __name__ == "__main__":
    r = classify_record("To,\nThe Station House Officer,\nKotwali Police Station\nSub: application regarding fire\n"
                        "I, the applicant, request ...")
    assert r["kind"] == "APPLICATION_TO_POLICE", r
    r = classify_record("मैं बयान देता हूँ ... रूबरू\n(हस्ताक्षर)\nउप निरीक्षक\nथाना सदर")
    assert r["kind"] == "STATEMENT_BEFORE_POLICE" and not r["observation_by_authority"], r
    assert classify_record("FIR No. 123/2026 registered u/s 285 at PS Kotwali\nSHO Kotwali Police Station")["kind"] == "FIR"
    assert classify_record("Documents required: FIR, fire brigade report")["kind"] == "NONE"
    print("ok")
