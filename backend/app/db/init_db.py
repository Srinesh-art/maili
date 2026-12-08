from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.security import hash_password
from app.models.email import EmailCategory
from app.models.system import AuditLog
from app.models.user import User

DEFAULT_CATEGORIES = [
    ("Startup Applications", "AIC-Startup-Applications", "preset0", "Startup-Applications", "New founder pitches, cohort applications, and screening requests"),
    ("Startup Progress and Incubation", "AIC-Startup-Progress", "preset1", "Startup-Progress", "Incubatee milestones, mentoring updates, and KPI reports"),
    ("Investment and Funding", "AIC-Investment-Funding", "preset2", "Investment-Funding", "VC/angel introductions, term sheets, grants, and funding inquiries"),
    ("Government and Institutional Partnerships", "AIC-Gov-Institutional", "preset3", "Gov-Institutional", "AIM, NITI Aayog, DST, university MoUs, and government programs"),
    ("Corporate Partnerships and CSR", "AIC-Corporate-CSR", "preset4", "Corporate-CSR", "CSR proposals, corporate innovation challenges, and sponsorships"),
    ("Internal Management", "AIC-Internal-Management", "preset5", "Internal-Management", "Team operations, HR, internal approvals, and leadership coordination"),
    ("Finance and Accounts", "AIC-Finance-Accounts", "preset6", "Finance-Accounts", "Invoices, audits, budgets, reimbursements, and tax compliance"),
    ("Events and Programs", "AIC-Events-Programs", "preset7", "Events-Programs", "Demo days, hackathons, workshops, and speaking invitations"),
    ("Meetings and Appointments", "AIC-Meetings", "preset8", "Meetings", "Calendar invites, 1-on-1 requests, and scheduling coordination"),
    ("General Communication", "AIC-General", "preset9", "General", "General inquiries, newsletters, and routine correspondence"),
    ("Urgent / Action Required", "AIC-Urgent-Action", "preset10", "Urgent-Action", "Time-sensitive escalations requiring immediate CEO attention"),
]


async def init_db(db: AsyncSession) -> None:
    settings = get_settings()

    # Bootstrap initial admin/ceo ONLY if no admin/ceo exists AND explicit env credentials are provided
    existing_admin = await db.scalar(
        select(User).where(User.role.in_(["admin", "ceo"])).limit(1)
    )
    if not existing_admin:
        if settings.initial_admin_email and settings.initial_admin_password:
            admin = User(
                email=settings.initial_admin_email,
                full_name="System Administrator",
                hashed_password=hash_password(settings.initial_admin_password),
                role="admin",
                is_active=True,
            )
            db.add(admin)
            await db.flush()
            db.add(
                AuditLog(
                    actor_type="system",
                    event_type="initial_admin_created",
                    entity_type="user",
                    entity_id=admin.id,
                    summary=f"Bootstrapped initial administrator {admin.email}",
                )
            )
        elif settings.initial_ceo_email and settings.initial_ceo_password:
            ceo = User(
                email=settings.initial_ceo_email,
                full_name=settings.initial_ceo_name,
                hashed_password=hash_password(settings.initial_ceo_password),
                role="ceo",
                is_active=True,
            )
            db.add(ceo)
            await db.flush()
            db.add(
                AuditLog(
                    actor_type="system",
                    event_type="initial_admin_created",
                    entity_type="user",
                    entity_id=ceo.id,
                    summary=f"Bootstrapped initial CEO account {ceo.email}",
                )
            )

    # Seed 11 categories if missing
    existing_cats = (await db.scalars(select(EmailCategory.name))).all()
    existing_set = set(existing_cats)
    for name, category_label, color, folder, desc in DEFAULT_CATEGORIES:
        if name not in existing_set:
            db.add(
                EmailCategory(
                    name=name,
                    category_label=category_label,
                    category_color=color,
                    description=desc,
                )
            )

    await db.commit()
