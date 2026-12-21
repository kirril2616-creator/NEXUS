from pydantic import BaseModel, Field

class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=8000)

class TaskCreate(BaseModel):
    title: str = Field(min_length=1, max_length=300)

class NoteCreate(BaseModel):
    title: str = Field(default="Заметка", max_length=200)
    body: str = Field(min_length=1, max_length=20000)
