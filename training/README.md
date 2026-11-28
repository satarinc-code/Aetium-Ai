# ฝึกโมเดลของคุณเอง (LoRA) — ไม่บังคับ

Aetium เรียนรู้เองอยู่แล้วผ่าน **ความจำ + ทักษะ** (ไม่ต้องฝึกโมเดล) ส่วนนี้สำหรับเมื่อใช้งานไปนานแล้ว
และอยากให้โมเดลเล็กเรียกเครื่องมือ/ตอบในแบบที่คุณชอบได้แม่นขึ้นอีก

1. ใช้ Aetium ไปเรื่อยๆ และกด 👍 ที่คำตอบที่ดี (ควรมี 200 แชตขึ้นไป)
2. ส่งออกข้อมูล: `python manage.py export-training` ได้ `data/training/aetium-train.jsonl`
   (ปิดบังรหัสผ่าน/เลขบัตร และตัดเนื้อหาจากเว็บ/ไฟล์ออกแล้ว แต่ยังเป็นข้อมูลส่วนตัว อย่าเผยแพร่)
3. ฝึกบน GPU ≥ 8 GB เช่น Google Colab (T4 ฟรี):
   ```
   pip install unsloth
   python train_lora.py aetium-train.jsonl
   ```
4. นำไฟล์ `.gguf` กลับมาที่ PC แล้วสร้างโมเดลใน Ollama (สร้างไฟล์ชื่อ `Modelfile`):
   ```
   FROM ./aetium-lora/unsloth.Q4_K_M.gguf
   ```
   `ollama create aetium-lora -f Modelfile`
5. **ประเมินก่อนใช้จริงเสมอ:** `python manage.py eval --model aetium-lora --repeat 3`
   เทียบกับ `python manage.py eval --model qwen3:4b-instruct --repeat 3` ถ้าดีกว่าจึงตั้ง `OLLAMA_MODEL=aetium-lora` ใน `.env`
