const express = require("express");
const { randomUUID } = require("crypto");
const db = require("../db");

const router = express.Router();
const TABLE = "user_preferences";
const PK = "id";
const COLUMNS = ["user_id", "preferred_translator_ids", "preferred_reciter_id", "daily_notification_enabled", "notification_time", "timezone", "font_size", "theme"];

function pick(body) {
  const row = {};
  for (const col of COLUMNS) {
    if (Object.prototype.hasOwnProperty.call(body, col)) row[col] = body[col];
  }
  return row;
}

// GET /api/user_preferences - list
router.get("/", (req, res) => {
  const rows = db.prepare(`SELECT * FROM ${TABLE} LIMIT 100`).all();
  res.json(rows);
});

// GET /api/user_preferences/:id - fetch one
router.get("/:id", (req, res) => {
  const row = db.prepare(`SELECT * FROM ${TABLE} WHERE ${PK} = ?`).get(req.params.id);
  if (!row) return res.status(404).json({ error: `${TABLE} not found` });
  res.json(row);
});

// POST /api/user_preferences - create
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

// PUT /api/user_preferences/:id - update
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

// DELETE /api/user_preferences/:id - remove
router.delete("/:id", (req, res) => {
  const info = db.prepare(`DELETE FROM ${TABLE} WHERE ${PK} = ?`).run(req.params.id);
  if (info.changes === 0) return res.status(404).json({ error: `${TABLE} not found` });
  res.status(204).end();
});

module.exports = router;
