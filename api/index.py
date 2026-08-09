import os
import re
import json
import time
import glob
import uuid
from flask import Flask, request, Response, jsonify, render_template
from dotenv import load_dotenv
from groq import Groq, RateLimitError

load_dotenv()

app = Flask(__name__, template_folder="../templates", static_folder="../static")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

SAVES_DIR = os.path.join("/tmp", "saves") if os.environ.get("VERCEL") else os.path.join(BASE_DIR, "../saves")
os.makedirs(SAVES_DIR, exist_ok=True)

DEFAULT_API_KEY = os.getenv("GROQ_API_KEY", "")

AVAILABLE_MODELS = ["llama-3.3-70b-versatile", "llama-3.1-8b-instant", "gemma2-9b-it"]
FALLBACK_MODEL = "llama-3.1-8b-instant"

AGENTS = ["agent_0", "agent_a", "agent_b", "agent_c"]
RANK_LABELS = ["I", "II", "III", "IV", "V"]

SAVE_ID_RE = re.compile(r"^[a-z0-9\-]+$")



def sse(event, data):
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def get_client(api_key_override=""):
    key = (api_key_override or "").strip() or DEFAULT_API_KEY
    if not key:
        return None
    try:
        return Groq(api_key=key)
    except Exception:
        return None


def get_rank(trust):
    idx = min(int(trust) // 25, len(RANK_LABELS) - 1)
    return idx + 1, RANK_LABELS[idx]


def call_once(client, model, system_prompt, user_content):
    """Non-streaming call, used for internal/meta prompts. Falls back on failure."""
    models_to_try = list(dict.fromkeys([model, FALLBACK_MODEL]))
    last_err = None
    for i, m in enumerate(models_to_try):
        try:
            res = client.chat.completions.create(
                model=m,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_content},
                ],
                temperature=0.2,
            )
            content = res.choices[0].message.content if res.choices else None
            if not content:
                raise ValueError("Response kosong dari model.")
            return content, m
        except RateLimitError as e:
            last_err = e
            if i == len(models_to_try) - 1:
                raise Exception("Rate limit tercapai di semua model.") from e
            time.sleep(1)
        except Exception as e:
            last_err = e
            if i == len(models_to_try) - 1:
                raise Exception(f"Semua model gagal merespons: {e}") from e
            time.sleep(1)
    raise Exception(f"Tidak ada model berhasil merespons: {last_err}")


def stream_agent(client, model, system_prompt, user_content):
    """Generator yielding text chunks (real token streaming). Falls back to another
    model only if the failure happens BEFORE any token was emitted, to avoid
    duplicating partial output on the client."""
    models_to_try = list(dict.fromkeys([model, FALLBACK_MODEL]))
    last_err = None
    for i, m in enumerate(models_to_try):
        started = False
        try:
            stream = client.chat.completions.create(
                model=m,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_content},
                ],
                temperature=0.2,
                stream=True,
            )
            for chunk in stream:
                delta = None
                if chunk.choices and chunk.choices[0].delta:
                    delta = chunk.choices[0].delta.content
                if delta:
                    started = True
                    yield delta
            if not started:
                raise ValueError("Response kosong dari model.")
            return
        except Exception as e:
            last_err = e
            if started:
                raise Exception(f"Stream terputus: {e}") from e
            if i == len(models_to_try) - 1:
                raise Exception(f"Semua model gagal merespons: {e}") from e
            time.sleep(1)
    raise Exception(f"Tidak ada model berhasil merespons: {last_err}")


def build_prompts(client, model, user_query):
    meta_prompt = f"""
Kamu adalah Agent 0 (Strategist Leader). Analisis topik user: "{user_query}"
Buatkan System Prompt spesifik untuk 3 agen:
1. AGENT A (BUILDER): Solusi teknis presisi tanpa basa-basi. Jika kurang data, tulis STATUS: NEED_CLARIFICATION.
2. AGENT B (CRITIC): HANYA mengkritik celah A di <jawaban_agent_a>. Dilarang mengulang isi A.
3. AGENT C (JUDGE): HANYA menilai perdebatan. Tulis STATUS: KONSISTEN atau STATUS: REVISI.

OUTPUT XML:
<prompt_a>[Instruksi A]</prompt_a>
<prompt_b>[Instruksi B]</prompt_b>
<prompt_c>[Instruksi C]</prompt_c>
"""
    res_text, _ = call_once(client, model, "Kamu adalah Meta-Prompt Architect.", meta_prompt)

    match_a = re.search(r"<prompt_a>(.*?)</prompt_a>", res_text, re.DOTALL)
    match_b = re.search(r"<prompt_b>(.*?)</prompt_b>", res_text, re.DOTALL)
    match_c = re.search(r"<prompt_c>(.*?)</prompt_c>", res_text, re.DOTALL)

    p_a = "IDENTITAS: AGENT A (Proposer).\n" + (match_a.group(1).strip() if match_a else "Berikan solusi teknis presisi.")
    p_b = "IDENTITAS: AGENT B (Strict Critic). TUGAS: Kritisi teks di <jawaban_agent_a>!\n" + (match_b.group(1).strip() if match_b else "Bongkar celah teknis dari Agent A.")
    p_c = "IDENTITAS: AGENT C (Judge). TUGAS: Beri status KONSISTEN atau REVISI.\n" + (match_c.group(1).strip() if match_c else "Evaluasi perdebatan A dan B.")

    return p_a, p_b, p_c


def _safe_id(save_id):
    return bool(save_id) and bool(SAVE_ID_RE.match(save_id))


def save_path(save_id):
    return os.path.join(SAVES_DIR, f"{save_id}.json")


def default_trust():
    return {a: 0 for a in AGENTS}


@app.route("/")
def index():
    return render_template(
        "index.html",
        has_env_key=bool(DEFAULT_API_KEY),
        models=AVAILABLE_MODELS,
    )



@app.route("/api/saves", methods=["GET"])
def list_saves():
    results = []
    for path in sorted(glob.glob(os.path.join(SAVES_DIR, "*.json")), key=os.path.getmtime, reverse=True):
        try:
            with open(path, "r", encoding="utf-8") as f:
                d = json.load(f)
            results.append({
                "id": os.path.splitext(os.path.basename(path))[0],
                "title": d.get("title", "Untitled"),
                "day": d.get("day", 1),
                "updated": d.get("updated", ""),
            })
        except Exception:
            continue
    return jsonify(results)


@app.route("/api/saves", methods=["POST"])
def create_save():
    payload = request.get_json(force=True, silent=True) or {}
    title = (payload.get("title") or "").strip() or f"Untitled Story {int(time.time())}"
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "story"
    save_id = f"{slug}-{uuid.uuid4().hex[:6]}"
    data = {
        "title": title,
        "day": 1,
        "trust": default_trust(),
        "messages": [],
        "updated": time.strftime("%Y-%m-%d %H:%M"),
    }
    with open(save_path(save_id), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    data["id"] = save_id
    return jsonify(data)


@app.route("/api/saves/<save_id>", methods=["GET"])
def get_save(save_id):
    if not _safe_id(save_id):
        return jsonify({"error": "ID tidak valid"}), 400
    p = save_path(save_id)
    if not os.path.exists(p):
        return jsonify({"error": "Save tidak ditemukan"}), 404
    with open(p, "r", encoding="utf-8") as f:
        data = json.load(f)
    data["id"] = save_id
    return jsonify(data)


@app.route("/api/saves/<save_id>", methods=["PUT"])
def update_save(save_id):
    if not _safe_id(save_id):
        return jsonify({"error": "ID tidak valid"}), 400
    p = save_path(save_id)
    if not os.path.exists(p):
        return jsonify({"error": "Save tidak ditemukan"}), 404
    payload = request.get_json(force=True, silent=True) or {}
    with open(p, "r", encoding="utf-8") as f:
        data = json.load(f)
    data["day"] = payload.get("day", data.get("day", 1))
    data["trust"] = payload.get("trust", data.get("trust", default_trust()))
    data["messages"] = payload.get("messages", data.get("messages", []))
    data["title"] = payload.get("title", data.get("title", "Untitled"))
    data["updated"] = time.strftime("%Y-%m-%d %H:%M")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    data["id"] = save_id
    return jsonify(data)


@app.route("/api/saves/<save_id>", methods=["DELETE"])
def delete_save(save_id):
    if not _safe_id(save_id):
        return jsonify({"error": "ID tidak valid"}), 400
    p = save_path(save_id)
    if os.path.exists(p):
        os.remove(p)
    return jsonify({"ok": True})



@app.route("/api/stream", methods=["POST"])
def api_stream():
    payload = request.get_json(force=True, silent=True) or {}
    user_message = (payload.get("message") or "").strip()
    model = payload.get("model") or AVAILABLE_MODELS[0]
    mode = payload.get("mode") or "brainstorm" # <-- Tangkap mode pilihan user
    
    if model not in AVAILABLE_MODELS:
        model = AVAILABLE_MODELS[0]
    try:
        max_retries = max(1, min(3, int(payload.get("max_retries") or 2)))
    except (TypeError, ValueError):
        max_retries = 2
    api_key_override = payload.get("api_key") or ""
    history = payload.get("history") or []
    trust = payload.get("trust") or default_trust()

    client = get_client(api_key_override)

    def gen():
        if client is None:
            yield sse("error", {"message": "Groq API Key belum diisi. Set GROQ_API_KEY di file .env!"})
            return
        if not user_message:
            yield sse("error", {"message": "Pesan tidak boleh kosong."})
            return

        try:
            history_context = "\n".join(
                f"{m.get('role','user')}: {m.get('content','')}" for m in history[-4:]
            )
            full_user_prompt = f"Riwayat Diskusi:\n{history_context}\n\nInput Baru User: {user_message}"

           
            if mode == "creative":
                yield sse("scene", {"active": "agent_a"})
                yield sse("status", {"message": "🚀 Agent A merancang solusi kreatif..."})
                yield sse("phase_start", {"phase": "agent_a"})
                
                prompt_a = "IDENTITAS: AGENT A (Creative Builder). Berikan solusi teknis presisi, ide out-of-the-box, dan kode siap pakai tanpa basa-basi!"
                out_a = ""
                for chunk in stream_agent(client, model, prompt_a, full_user_prompt):
                    out_a += chunk
                    yield sse("token", {"phase": "agent_a", "chunk": chunk})
                yield sse("agent_done", {"phase": "agent_a", "text": out_a})

            
                new_trust = dict(trust)
                new_trust["agent_a"] = min(100, new_trust.get("agent_a", 0) + 10)
                yield sse("complete", {
                    "final": out_a, "agent_a": out_a, "agent_b": "", "agent_c": "",
                    "trust": new_trust, "rank_ups": [], "day_increment": 1, "consensus": True
                })
                return

           
            elif mode == "critics":
                yield sse("scene", {"active": "agent_b"})
                yield sse("status", {"message": "⚔️ Agent B membongkar celah & kritik..."})
                yield sse("phase_start", {"phase": "agent_b"})
                
                prompt_b = "IDENTITAS: AGENT B (Strict Critic). Bongkar celah teknis, potensi bug, dan kelemahan logika dari input user berikut secara tajam dan objektif!"
                out_b = ""
                for chunk in stream_agent(client, model, prompt_b, full_user_prompt):
                    out_b += chunk
                    yield sse("token", {"phase": "agent_b", "chunk": chunk})
                yield sse("agent_done", {"phase": "agent_b", "text": out_b})

                new_trust = dict(trust)
                new_trust["agent_b"] = min(100, new_trust.get("agent_b", 0) + 10)
                yield sse("complete", {
                    "final": out_b, "agent_a": "", "agent_b": out_b, "agent_c": "",
                    "trust": new_trust, "rank_ups": [], "day_increment": 1, "consensus": True
                })
                return

           
            elif mode == "conclusion":
                yield sse("scene", {"active": "agent_c"})
                yield sse("status", {"message": "⚖️ Agent C merumuskan advice & vonis..."})
                yield sse("phase_start", {"phase": "agent_c"})
                
                prompt_c = "IDENTITAS: AGENT C (Judge & Advisor). Berikan kesimpulan ringkas, advice strategis, dan keputusan terbaik untuk masalah user berikut!"
                out_c = ""
                for chunk in stream_agent(client, model, prompt_c, full_user_prompt):
                    out_c += chunk
                    yield sse("token", {"phase": "agent_c", "chunk": chunk})
                yield sse("agent_done", {"phase": "agent_c", "text": out_c})

                new_trust = dict(trust)
                new_trust["agent_c"] = min(100, new_trust.get("agent_c", 0) + 10)
                yield sse("complete", {
                    "final": out_c, "agent_a": "", "agent_b": "", "agent_c": out_c,
                    "trust": new_trust, "rank_ups": [], "day_increment": 1, "consensus": True
                })
                return

          
            elif mode == "architect":
                yield sse("scene", {"active": "agent_0"})
                yield sse("status", {"message": "👑 Agent 0 merancang peta jalan sistem..."})
                yield sse("phase_start", {"phase": "agent_0"})
                
                prompt_0 = "IDENTITAS: AGENT 0 (Master Architect & Strategist). Breakdown masalah besar user ini menjadi roadmap langkah demi langkah, struktur sistem, dan panduan eksekusi tingkat tinggi."
                out_0 = ""
                for chunk in stream_agent(client, model, prompt_0, full_user_prompt):
                    out_0 += chunk
                    yield sse("token", {"phase": "agent_0", "chunk": chunk})
                yield sse("agent_done", {"phase": "agent_0", "text": out_0})

                new_trust = dict(trust)
                new_trust["agent_0"] = min(100, new_trust.get("agent_0", 0) + 15)
                yield sse("complete", {
                    "final": out_0, "agent_a": "", "agent_b": "", "agent_c": "",
                    "trust": new_trust, "rank_ups": [], "day_increment": 1, "consensus": True
                })
                return

           
            else:
                yield sse("scene", {"active": "agent_0"})
                yield sse("status", {"message": " Agent 0 meracik instruksi arena debat..."})
                prompt_a, prompt_b, prompt_c = build_prompts(client, model, user_message)
                intro_text = "Full Arena aktif! Agent A, B, C, mulai eksekusi debat konsensus!"
                yield sse("phase_start", {"phase": "agent_0"})
                yield sse("agent_done", {"phase": "agent_0", "text": intro_text})

                current_a, feedback_b, feedback_c, final_out = "", "", "", ""

                for iteration in range(1, max_retries + 1):
                    # Agent A(biar ga lupa :v)
                    yield sse("scene", {"active": "agent_a"})
                    yield sse("status", {"message": f"🏗️ Agent A menyusun solusi (Siklus {iteration})..."})
                    yield sse("phase_start", {"phase": "agent_a", "iteration": iteration})
                    input_a = full_user_prompt
                    if current_a:
                        input_a += f"\n\nJawabanmu Sebelumnya:\n{current_a}\n\nKritik B:\n{feedback_b}\n\nCatatan C:\n{feedback_c}\n\nPerbaiki jawabanmu!"
                    current_a = ""
                    for chunk in stream_agent(client, model, prompt_a, input_a):
                        current_a += chunk
                        yield sse("token", {"phase": "agent_a", "chunk": chunk})
                    yield sse("agent_done", {"phase": "agent_a", "text": current_a})

                    if "NEED_CLARIFICATION" in current_a.upper():
                        yield sse("clarification", {"phase": "agent_a", "text": current_a})
                        yield sse("scene", {"active": None})
                        yield sse("complete", {
                            "final": current_a, "agent_a": current_a, "agent_b": "", "agent_c": "",
                            "trust": trust, "rank_ups": [], "day_increment": 0, "consensus": False, "clarification": True,
                        })
                        return

                    # Agent B
                    yield sse("scene", {"active": "agent_b"})
                    yield sse("status", {"message": f"🔍 Agent B mengecek celah (Siklus {iteration})..."})
                    yield sse("phase_start", {"phase": "agent_b", "iteration": iteration})
                    input_b = f"Pertanyaan User: {user_message}\n\n<jawaban_agent_a>\n{current_a}\n</jawaban_agent_a>\n\nTugasmu: Analisis celah teknis!"
                    feedback_b = ""
                    for chunk in stream_agent(client, model, prompt_b, input_b):
                        feedback_b += chunk
                        yield sse("token", {"phase": "agent_b", "chunk": chunk})
                    yield sse("agent_done", {"phase": "agent_b", "text": feedback_b})

                    # Agent C
                    yield sse("scene", {"active": "agent_c"})
                    yield sse("status", {"message": f"⚖️ Agent C mengevaluasi (Siklus {iteration})..."})
                    yield sse("phase_start", {"phase": "agent_c", "iteration": iteration})
                    input_c = f"Pertanyaan User: {user_message}\n\n<jawaban_agent_a>\n{current_a}\n</jawaban_agent_a>\n\n<kritik_agent_b>\n{feedback_b}\n</kritik_agent_b>\n\nTugasmu: Berikan vonis KONSISTEN / REVISI!"
                    feedback_c = ""
                    for chunk in stream_agent(client, model, prompt_c, input_c):
                        feedback_c += chunk
                        yield sse("token", {"phase": "agent_c", "chunk": chunk})
                    yield sse("agent_done", {"phase": "agent_c", "text": feedback_c})

                    consensus = "KONSISTEN" in feedback_c.upper()

                    if consensus or iteration == max_retries:
                        yield sse("scene", {"active": "agent_0"})
                        yield sse("status", {"message": "👑 Merangkum Konsensus Final..."})
                        yield sse("phase_start", {"phase": "final", "iteration": iteration})
                        final_prompt = f"Berdasarkan debat Agent A ({current_a}), kritik Agent B ({feedback_b}), dan vonis Agent C ({feedback_c}), buatkan rangkuman solusi akhir yang paling presisi."
                        final_out = ""
                        for chunk in stream_agent(client, model, "Kamu adalah pembuat rangkuman eksekutif.", final_prompt):
                            final_out += chunk
                            yield sse("token", {"phase": "final", "chunk": chunk})
                        yield sse("agent_done", {"phase": "final", "text": final_out})

                        gain = 15 if consensus else 4
                        old_ranks = {k: get_rank(trust.get(k, 0))[0] for k in AGENTS}
                        new_trust = dict(trust)
                        for k in ["agent_a", "agent_b", "agent_c"]:
                            new_trust[k] = min(100, new_trust.get(k, 0) + gain)
                        new_trust["agent_0"] = min(100, new_trust.get("agent_0", 0) + max(2, gain - 5))
                        rank_ups = []
                        for k in AGENTS:
                            new_rank, new_label = get_rank(new_trust[k])
                            if new_rank > old_ranks[k]:
                                rank_ups.append({"agent": k, "rank": new_label})

                        yield sse("complete", {
                            "final": final_out, "agent_a": current_a, "agent_b": feedback_b, "agent_c": feedback_c,
                            "trust": new_trust, "rank_ups": rank_ups, "day_increment": 1,
                            "consensus": consensus, "clarification": False,
                        })
                        return
                    else:
                        yield sse("status", {"message": f"⚠️ Siklus {iteration} belum konsisten. Melanjutkan..."})

        except Exception as e:
            yield sse("error", {"message": str(e)})

    return Response(
        gen(),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


if __name__ == "__main__":
    port = int(os.getenv("PORT", "5000"))
    app.run(host="0.0.0.0", port=port, debug=True, threaded=True)