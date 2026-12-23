//! Static tutor content.

pub const VOICES: [(&str, &str); 5] = [
    ("jf_alpha", "Alpha"),
    ("jm_kumo", "Kumo"),
    ("jf_nezumi", "Nezumi"),
    ("jf_tebukuro", "Tebukuro"),
    ("jf_gongitsune", "Gongitsune"),
];

pub const JLPT_LEVELS: [&str; 5] = ["N5", "N4", "N3", "N2", "N1"];

pub const LLM_PRESET_ORDER: [(&str, &str); 5] = [
    ("local_llama", "Local llama.cpp"),
    ("ollama", "Ollama"),
    ("openrouter", "OpenRouter"),
    ("openai", "OpenAI"),
    ("custom", "Custom"),
];

pub const TTS_BACKEND_ORDER: [(&str, &str); 6] = [
    ("kokoro", "Kokoro"),
    ("qwen3_tts", "Qwen3-TTS"),
    ("cosyvoice", "CosyVoice"),
    ("chatterbox", "Chatterbox"),
    ("piper", "Piper"),
    ("openai_compat", "OpenAI Compat"),
];

pub const PHRASES: [(&str, &str, &str); 12] = [
    ("おばあさんはコーヒーを飲みます。", "おばあさんはこーひーをのみます。", "obāsan wa kōhī o nomimasu."),
    ("がっこうへ行きます。", "がっこうへいきます。", "gakkō e ikimasu."),
    ("ちょっと待ってください。", "ちょっとまってください。", "chotto matte kudasai."),
    ("ここは静かです。", "ここはしずかです。", "koko wa shizuka desu."),
    ("ありがとうございます。", "ありがとうございます。", "arigatō gozaimasu."),
    ("すみません、水をください。", "すみません、みずをください。", "sumimasen, mizu o kudasai."),
    ("日本語を勉強しています。", "にほんごをべんきょうしています。", "nihongo o benkyō shite imasu."),
    ("ゆっくり話してください。", "ゆっくりはなしてください。", "yukkuri hanashite kudasai."),
    ("一緒に帰りましょう。", "いっしょにかえりましょう。", "issho ni kaerimashō."),
    ("新幹線で大阪に行きます。", "しんかんせんでおおさかにいきます。", "shinkansen de Ōsaka ni ikimasu."),
    ("富士山は高いです。", "ふじさんはたかいです。", "Fujisan wa takai desu."),
    ("音楽を聞くのが好きです。", "おんがくをきくのがすきです。", "ongaku o kiku no ga suki desu."),
];

pub const WELCOME_PROMPTS: [&str; 4] = [
    "Explain は vs が simply.",
    "Correct my Japanese: 私はコーヒーが飲みたいです。",
    "Teach me how to order at an izakaya.",
    "How do I pronounce らりるれろ?",
];
