"""The accounts every organisation starts with. A proposal, not reviewed by an accountant, see
docs/accounting.md."""

from typing import NamedTuple


class Start(NamedTuple):
    code: str
    name: str
    type: str
    role: str | None = None
    money: bool = False
    control: bool = False


CHART: tuple[Start, ...] = (
    Start("1000", "Cash", "asset", "cash", money=True),
    Start("1010", "M-Pesa", "asset", "mpesa", money=True),
    Start("1020", "Bank", "asset", "bank", money=True),
    Start("1030", "Cheques not yet paid in", "asset", "cheque", money=True),
    Start("1040", "Other money received", "asset", "other", money=True),
    Start("1100", "Owed by customers", "asset", "receivable", control=True),
    Start("1200", "Goods in stock", "asset", "inventory", control=True),
    Start("1210", "Goods sent, not invoiced", "asset", "uninvoiced_goods", control=True),
    Start("1300", "Tax to claim back", "asset", "input_tax"),
    Start("1400", "Prepaid costs", "asset"),
    Start("1500", "Vehicles and equipment", "asset"),
    Start("1510", "Wear of vehicles and equipment", "asset"),
    Start("2000", "Owed to suppliers", "liability", "supplier_payable", control=True),
    Start("2010", "Goods received, cost not settled", "liability", "purchases_clearing", control=True),
    Start("2050", "Owed for costs", "liability", "other_payable", control=True),
    Start("2100", "Paid in advance by customers", "liability", "customer_deposits", control=True),
    Start("2200", "Sales tax collected", "liability", "output_tax"),
    Start("2300", "Loans", "liability"),
    Start("2400", "Other debts", "liability"),
    Start("3000", "Capital of the owners", "equity"),
    Start("3010", "Taken out by the owners", "equity"),
    Start("3100", "Opening balances", "equity", "opening"),
    Start("4000", "Sales", "income", "sales"),
    Start("4010", "Credit notes to customers", "income", "sales_credits"),
    Start("5000", "Cost of goods sold", "cost_of_sales", "cogs"),
    Start("5010", "Lost, damaged and found goods", "cost_of_sales", "stock_losses"),
    Start("5020", "Purchase differences and supplier credits", "cost_of_sales", "purchase_differences"),
    Start("6000", "Rent", "expense"),
    Start("6010", "Wages", "expense"),
    Start("6020", "Transport and delivery", "expense"),
    Start("6030", "Water, power and telephone", "expense"),
    Start("6040", "Marketing and field research", "expense"),
    Start("6050", "Bank and M-Pesa charges", "expense"),
    Start("6060", "Insurance and licences", "expense"),
    Start("6070", "Repairs", "expense"),
    Start("6080", "Accountant, lawyer and software", "expense"),
    Start("6090", "Goods used by ourselves", "expense", "own_use"),
    Start("6100", "Wear of vehicles and equipment, cost", "expense"),
    Start("6900", "Other costs", "expense"),
    Start("7000", "Exchange differences", "other", "exchange_differences"),
    Start("7010", "Interest", "other"),
    Start("7020", "Other income", "other"),
    Start("7100", "Tax on profit", "other"),
)
ROLES = frozenset(a.role for a in CHART if a.role)
METHODS = ("cash", "mpesa", "bank", "cheque", "other")
