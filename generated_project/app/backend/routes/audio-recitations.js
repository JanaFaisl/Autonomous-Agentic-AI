const express = require("express");
const { randomUUID } = require("crypto");
const db = require("../db");

const router = express.Router();
const TABLE = "audio_recitations";
const PK = "id";
const COLUMNS = ["verse_id", "reciter_id", "audio_url", "duration_seconds", "file_format"];

function pick(body) {
  const row = {};
  for (const col of COLUMNS) {
    if (Object.prototype.hasOwnProperty.call(body, col)) row[col] = body[col];
  }
  return row;
}

// GET /api/audio_recitations - list
router.get("/", (req, res) => {
  const rows = db.prepare(`SELECT * FROM ${TABLE} LIMIT 100`).all();
  res.json(rows);
});

// GET /api/audio_recitations/:id - fetch one
router.get("/:id", (req, res) => {
  const row = db.prepare(`SELECT * FROM ${TABLE} WHERE ${PK} = ?`).get(req.params.id);
  if (!row) return res.status(404).json({ error: `${TABLE} not found` });
  res.json(row);
});

// POST /api/audio_recitations - create
router.post("/", (req, res) => {
  const data = pick(req.body || {});
  const id = (req.body && req.body[PK]) || randomUUID();
  const cols = [PK, ...Object.keys(data)];
  const values = [id, ...Object.keys(data).map((c) => data[c])];
  const placeholders = cols.map(() => "?").join(", ");
  const stmt = db.prepare(`INSERT INTO ${TABLE} (${cols.join(", ")}) VALUES (${placeholders})`);
  stmt.run(...values);
  const created = db.prepare(`SELECT * FROM ${TABLE} WHERE ${PK} = ?`).get(id);
  res.status(201).json(created || { [PK]: id, ...data });
});

// PUT /api/audio_recitations/:id - update
router.put("/:id", (req, res) => {
  const data = pick(req.body || {});
  const cols = Object.keys(data);
  if (cols.length === 0) return res.status(400).json({ error: "No valid fields in body" });
  const assignments = cols.map((c) => `${c} = ?`).join(", ");
  const stmt = db.prepare(`UPDATE ${TABLE} SET ${assignments} WHERE ${PK} = ?`);
  const info = stmt.run(...cols.map((c) => data[c]), req.params.id);
  if (info.changes === 0) return res.status(404).json({ error: `${TABLE} not found` });
  const updated = db.prepare(`SELECT * FROM ${TABLE} WHERE ${PK} = ?`).get(req.params.id);
  res.json(updated);
});

// DELETE /api/audio_recitations/:id - remove
router.delete("/:id", (req, res) => {
  const info = db.prepare(`DELETE FROM ${TABLE} WHERE ${PK} = ?`).run(req.params.id);
  if (info.changes === 0) return res.status(404).json({ error: `${TABLE} not found` });
  res.status(204).end();
});

module.exports = router;
