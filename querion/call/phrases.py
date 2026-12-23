"""What Querion says by itself on a call: at the door, at the end, and when something goes wrong. English and Hindi.

Nothing here before the door is open names the company or the caller. The Hindi sentences have no gender, since the voice can be a
woman's or a man's.
"""

from __future__ import annotations

ENGLISH = {
    "ask code": "Hello. Please say your code.",
    "more": "Go on.",
    "again": "Please say the whole code.",
    "wrong": "That code isn't right. Try again.",
    "shut": "I can't take a code now. Try again tomorrow. Goodbye.",
    "wrong last": "That code isn't right either. Goodbye.",
    "stranger": "Hello. This number only answers people it knows. Goodbye.",
    "no code": "Hello. This line has no code yet, so I can't say any figures. Run querion setup on the computer where Querion runs, "
               "and choose a code for calls. Goodbye.",
    "hello": "Hello {name}. What would you like to know?",
    "in": "Thank you, {name}. What would you like to know?",
    "limit": "You have asked {count} questions today, which is the limit. You can ask again tomorrow.",
    "failed": "Something went wrong on my side. Ask me again, please.",
    "soon": "This call ends in less than a minute.",
    "over": "The time for this call is up. Goodbye.",
}
HINDI = {
    "ask code": "नमस्ते। अपना कोड बोलिए।",
    "more": "आगे बोलिए।",
    "again": "पूरा कोड बोलिए।",
    "wrong": "यह कोड सही नहीं है। फिर से बोलिए।",
    "shut": "अभी कोड नहीं लिया जा सकता। कल फिर कोशिश कीजिए। नमस्ते।",
    "wrong last": "यह कोड भी सही नहीं है। नमस्ते।",
    "stranger": "नमस्ते। यह नंबर सिर्फ़ जाने हुए लोगों को जवाब देता है। नमस्ते।",
    "no code": "नमस्ते। इस लाइन का अभी कोई कोड नहीं है, इसलिए आँकड़े नहीं बताए जा सकते। जिस कंप्यूटर पर Querion चलता है, वहाँ querion setup चलाइए "
               "और कॉल के लिए कोड चुनिए। नमस्ते।",
    "hello": "नमस्ते {name}। आप क्या जानना चाहते हैं?",
    "in": "धन्यवाद {name}। आप क्या जानना चाहते हैं?",
    "limit": "आज आपने {count} सवाल पूछ लिए हैं, और यही सीमा है। कल फिर पूछिए।",
    "failed": "मेरी तरफ़ से कुछ गड़बड़ हुई। कृपया फिर से पूछिए।",
    "soon": "यह कॉल एक मिनट से कम समय में ख़त्म होगी।",
    "over": "इस कॉल का समय पूरा हो गया। नमस्ते।",
}


_DOING = (("Reading ", "{} देखा जा रहा है।"), ("Making the ", "{} बनाया जा रहा है।"), ("Checking the figures", "आँकड़ों की जाँच हो रही है।"))


def hindi(language: str) -> bool:
    return language.strip().lower() in ("hi", "hi-in", "hin", "hindi", "हिन्दी", "हिंदी")


def say(phrase: str, language: str = "", **filled: object) -> str:
    words = (HINDI if hindi(language) else ENGLISH)[phrase]
    text = words.format(**{"name": "", **filled})
    return text.replace(" .", ".").replace(",.", ".").replace(" ।", "।")


def doing(status: str, in_hindi: bool) -> str:
    """What Querion is looking at, as a sentence. Empty when there is no good way to say it in Hindi."""
    status = status.strip().rstrip(".")
    if not in_hindi:
        return f"{status}." if status else ""
    return next((words.format(status.removeprefix(start).strip()) for start, words in _DOING if status.startswith(start)), "")
