"""GOD PANEL. Роутеры администратора; `public` (отказ посторонним) — строго последним."""
from handlers.admin import (
    admins_admin,
    analytics_admin,
    broadcast_admin,
    content_admin,
    donate_admin,
    events_admin,
    extras_admin,
    home,
    mirrors_admin,
    misc_admin,
    partners_admin,
    tools_admin,
    games_admin,
    payments_admin,
    promos_admin,
    recovery_admin,
    settings,
    tasks_admin,
    texts_admin,
    tickets_admin,
    users,
)

ADMIN_ROUTERS = [
    home.router, settings.router, users.router, content_admin.router, tasks_admin.router,
    events_admin.router, broadcast_admin.router, tickets_admin.router, payments_admin.router,
    analytics_admin.router, misc_admin.router, mirrors_admin.router, admins_admin.router,
    promos_admin.router, recovery_admin.router, extras_admin.router, partners_admin.router, tools_admin.router, games_admin.router,
    donate_admin.router, texts_admin.router,
]
PUBLIC_ROUTER = home.public
