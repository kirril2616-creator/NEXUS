from fastapi import FastAPI, Depends, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session
from sqlalchemy import select
from .db import init_db, get_db
from .models import Task, Note, User
from .schemas import ChatRequest, TaskCreate, NoteCreate
from .security import current_user
from .agent import ask_nexus

app = FastAPI(title="NEXUS AI API", version="0.1.0", description="Personal Telegram AI workspace")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=False, allow_methods=["*"], allow_headers=["*"])

@app.on_event("startup")
def startup():
    init_db()

@app.get("/health")
def health():
    return {"status": "online", "service": "NEXUS AI", "version": "0.1.0"}

@app.get("/api/me")
def me(user=Depends(current_user), db: Session = Depends(get_db)):
    record = db.scalar(select(User).where(User.telegram_id == user["id"]))
    if not record:
        record = User(telegram_id=user["id"], username=user.get("username"))
        db.add(record)
        db.commit()
    return {"telegram_id": user["id"], "username": user.get("username")}

@app.get("/api/dashboard")
def dashboard(user=Depends(current_user), db: Session = Depends(get_db)):
    tasks = db.scalars(select(Task).where(Task.telegram_id == user["id"])).all()
    notes = db.scalars(select(Note).where(Note.telegram_id == user["id"])).all()
    return {"tasks_total": len(tasks), "tasks_open": sum(not t.done for t in tasks), "notes_total": len(notes), "modules": ["assistant", "tasks", "notes", "system"]}

@app.get("/api/tasks")
def list_tasks(user=Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(Task).where(Task.telegram_id == user["id"]).order_by(Task.id.desc())).all()
    return [{"id": t.id, "title": t.title, "done": t.done} for t in rows]

@app.post("/api/tasks")
def create_task(data: TaskCreate, user=Depends(current_user), db: Session = Depends(get_db)):
    task = Task(telegram_id=user["id"], title=data.title.strip())
    db.add(task); db.commit(); db.refresh(task)
    return {"id": task.id, "title": task.title, "done": task.done}

@app.patch("/api/tasks/{task_id}/toggle")
def toggle_task(task_id: int, user=Depends(current_user), db: Session = Depends(get_db)):
    task = db.scalar(select(Task).where(Task.id == task_id, Task.telegram_id == user["id"]))
    if not task: raise HTTPException(status_code=404, detail="Task not found")
    task.done = not task.done; db.commit()
    return {"id": task.id, "done": task.done}

@app.delete("/api/tasks/{task_id}")
def delete_task(task_id: int, user=Depends(current_user), db: Session = Depends(get_db)):
    task = db.scalar(select(Task).where(Task.id == task_id, Task.telegram_id == user["id"]))
    if not task: raise HTTPException(status_code=404, detail="Task not found")
    db.delete(task); db.commit()
    return {"deleted": True}

@app.get("/api/notes")
def list_notes(user=Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(Note).where(Note.telegram_id == user["id"]).order_by(Note.id.desc())).all()
    return [{"id": n.id, "title": n.title, "body": n.body} for n in rows]

@app.post("/api/notes")
def create_note(data: NoteCreate, user=Depends(current_user), db: Session = Depends(get_db)):
    note = Note(telegram_id=user["id"], title=data.title.strip() or "Заметка", body=data.body)
    db.add(note); db.commit(); db.refresh(note)
    return {"id": note.id, "title": note.title}

@app.post("/api/assistant/chat")
def chat(data: ChatRequest, user=Depends(current_user), db: Session = Depends(get_db)):
    tasks = db.scalars(select(Task).where(Task.telegram_id == user["id"])).all()
    notes = db.scalars(select(Note).where(Note.telegram_id == user["id"])).all()
    context = {"telegram_id": user["id"], "tasks_total": len(tasks), "tasks_open": sum(not t.done for t in tasks), "notes_total": len(notes), "modules": ["tasks", "notes", "dashboard"]}
    return {"reply": ask_nexus(data.message, context), "context": context}
