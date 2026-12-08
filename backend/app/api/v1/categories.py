from typing import Optional
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.api.deps import get_current_user, require_roles
from app.db.session import get_db
from app.models.email import EmailCategory
from app.models.system import AuditLog
from app.models.user import User

router = APIRouter(prefix="/categories", tags=["Email Categories"])

class CategoryConfigUpdate(BaseModel):
    category_label: Optional[str] = None
    category_color: Optional[str] = None

@router.get("")
async def list_categories(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    cats = (await db.scalars(select(EmailCategory).order_by(EmailCategory.name))).all()
    return [{"id": c.id, "name": c.name, "category_label": c.category_label, "category_color": c.category_color, "description": c.description} for c in cats]

@router.patch("/{category_id}")
async def update_category_mapping(category_id: str, payload: CategoryConfigUpdate, db: AsyncSession = Depends(get_db), current_user: User = Depends(require_roles("ceo", "admin"))):
    cat = await db.scalar(select(EmailCategory).where(EmailCategory.id == category_id))
    if not cat:
        raise HTTPException(status_code=404, detail="Category not found")
    if payload.category_label is not None:
        cat.category_label = payload.category_label
    if payload.category_color is not None:
        cat.category_color = payload.category_color
    db.add(AuditLog(actor_user_id=current_user.id, actor_type="user", event_type="category_mapping_updated", entity_type="email_category", entity_id=cat.id, summary=f"Updated local email category for '{cat.name}'"))
    await db.commit()
    await db.refresh(cat)
    return {"id": cat.id, "name": cat.name, "category_label": cat.category_label, "category_color": cat.category_color}
