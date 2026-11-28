"""ฝึก LoRA ให้โมเดลเล็กทำงานแบบที่ผู้ใช้ชอบ (ต้องมี GPU NVIDIA ≥ 8 GB เช่น Google Colab T4 ฟรี — GTX 1650 4 GB ไม่พอ)

ขั้นตอน (ดู training/README.md):
  1) บน PC:   python manage.py export-training            -> data/training/aetium-train.jsonl
  2) บน Colab: pip install unsloth   แล้วอัปโหลดไฟล์ .jsonl
               python train_lora.py aetium-train.jsonl --base unsloth/Qwen3-4B-Instruct-2507
  3) ได้ไฟล์ aetium-lora.gguf -> สร้างโมเดลใน Ollama ด้วย Modelfile (ADAPTER) แล้วตั้ง OLLAMA_MODEL=aetium-lora
ควรมีอย่างน้อยราว 200 แชตที่กด 👍 ข้อมูลน้อยกว่านี้ใช้ "ทักษะ" + ความจำได้ผลดีกว่า
หลังฝึก รัน python manage.py eval --model aetium-lora เทียบกับโมเดลเดิมก่อนใช้จริงเสมอ
"""
from __future__ import annotations

import argparse
import json


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("data")
    ap.add_argument("--base", default="unsloth/Qwen3-4B-Instruct-2507")
    ap.add_argument("--epochs", type=int, default=2)
    ap.add_argument("--rank", type=int, default=16)
    ap.add_argument("--out", default="aetium-lora")
    a = ap.parse_args()

    from datasets import Dataset
    from trl import SFTConfig, SFTTrainer
    from unsloth import FastLanguageModel

    rows = [json.loads(x) for x in open(a.data, encoding="utf-8") if x.strip()]
    print(f"ข้อมูล {len(rows)} แชต")
    model, tok = FastLanguageModel.from_pretrained(a.base, max_seq_length=4096, load_in_4bit=True)
    model = FastLanguageModel.get_peft_model(model, r=a.rank, lora_alpha=a.rank * 2, lora_dropout=0,
                                             target_modules=["q_proj", "k_proj", "v_proj", "o_proj",
                                                             "gate_proj", "up_proj", "down_proj"])

    def fmt(r):
        return {"text": tok.apply_chat_template(r["messages"], tools=r.get("tools") or None, tokenize=False)}
    ds = Dataset.from_list(rows).map(fmt, remove_columns=["messages", "tools"])
    SFTTrainer(model=model, tokenizer=tok, train_dataset=ds,
               args=SFTConfig(per_device_train_batch_size=2, gradient_accumulation_steps=4, num_train_epochs=a.epochs,
                              learning_rate=2e-4, logging_steps=5, output_dir="out", dataset_text_field="text")).train()
    model.save_pretrained_gguf(a.out, tok, quantization_method="q4_k_m")
    print(f"เสร็จ: {a.out}/ (ไฟล์ .gguf) ดู training/README.md ขั้นที่ 3")


if __name__ == "__main__":
    main()
