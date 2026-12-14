from handlers.cmds import router as cmds_router
from handlers.start import router as start_router
from handlers.partners import router as partners_router
from handlers.profile import router as profile_router
from handlers.shop import router as shop_router
from handlers.tops import router as tops_router
from handlers.referrals import router as referrals_router
from handlers.support import router as support_router
from handlers.tasks import router as tasks_router
from handlers.content import router as content_router
from handlers.admin import ADMIN_ROUTERS, PUBLIC_ROUTER

from handlers.favs import router as favs_router  # noqa: E402
from handlers.gifts import router as gifts_router  # noqa: E402
from handlers.games import router as games_router  # noqa: E402
from handlers.modpanel import router as modpanel_router  # noqa: E402

# Порядок важен: админские роутеры — до пользовательского контента,
# роутер отказа для посторонних (`PUBLIC_ROUTER`) — строго последним.
ALL_ROUTERS = [
    *ADMIN_ROUTERS,
    cmds_router,
    start_router,
    partners_router,
    profile_router,
    shop_router,
    tops_router,
    referrals_router,
    support_router,
    tasks_router,
    favs_router,
    gifts_router,
    games_router,
    modpanel_router,
    content_router,
    PUBLIC_ROUTER,
]
