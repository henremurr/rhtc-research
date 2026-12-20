from app.api import app
from app.options.api import app as options_app, watchlist_db_path
from app.options.dashboard_review import router as dashboard_review_router
from app.options.holdings_report import router as holdings_report_router
from app.options.trading_import import register

register(options_app, watchlist_db_path)
options_app.include_router(dashboard_review_router)

options_app.include_router(holdings_report_router)

from app.options.tax_expenses import router as tax_expenses_router
options_app.include_router(tax_expenses_router)
