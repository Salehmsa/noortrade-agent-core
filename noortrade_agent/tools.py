"""
tools.py - what the agent is able to do. Nothing else.

The model never touches the database directly; every query passes through
run_sql() here, which delegates to sql_guard.run_select().

Three parts:
  1. SCHEMA_DESCRIPTION : everything the model knows about the data
  2. TOOLS              : the tool definitions sent to the API
  3. execute_tool       : the dispatcher (unknown tool or bad arguments
                          come back as text, never as an exception)

SCHEMA_DESCRIPTION is the most important text in the project: the model
cannot see the data, only this. Rules 10 and 11 are the case-study fix
(gross profit ignores returns) described in the README.
"""

from __future__ import annotations

from .config import get_settings
from .dataset import FIRST_DATE, LAST_DATE, ORDERS
from .sql_guard import run_select

SCHEMA_DESCRIPTION = """
قاعدة بيانات NoorTrade — شركة تجزئة سعودية. SQLite. قراءة فقط.

═══ العرض الرئيسي: v_sales ═══
استخدم هذا العرض لمعظم الأسئلة. يدمج الطلبات والمنتجات والمرتجعات مسبقاً.

  Order_ID          TEXT     معرّف الطلب
  Order_Date        TEXT     تاريخ الطلب بصيغة 'YYYY-MM-DD' (نص وليس تاريخاً)
  Customer_ID       TEXT     معرّف العميل
  Product_ID        TEXT     معرّف المنتج
  Product_Name      TEXT     اسم المنتج بالإنجليزية
  Category          TEXT     الفئة: Electronics, Sports, Home, Fashion, Beauty
  Quantity          INTEGER  الكمية
  Unit_Price        INTEGER  سعر الوحدة قبل الخصم بالريال
  Discount_Pct      REAL     الخصم ككسر عشري من 0 إلى 0.3  (0.15 يعني 15%)
  Total_SAR         REAL     ★ الإيراد الفعلي بعد الخصم — استخدمه لكل أسئلة المبيعات
  Unit_Cost         REAL     تكلفة الوحدة بالريال
  Gross_Profit_SAR  REAL     ★ الربح الإجمالي المحسوب مسبقاً = Total_SAR - (Unit_Cost * Quantity)
  Channel           TEXT     قناة البيع: App, Online, Store
  City              TEXT     Riyadh, Jeddah, Dammam, Khobar, Mecca, Medina, Tabuk, Abha
  Payment_Method    TEXT     طريقة الدفع
  Is_Returned       INTEGER  1 إذا أُرجع الطلب، 0 إذا لا
  Refund_Amount     REAL     مبلغ الاسترداد، NULL إذا لم يُرجع
  Return_Reason     TEXT     سبب الإرجاع، NULL إذا لم يُرجع

═══ الجداول الأساسية ═══
orders     (__ORDERS__) : Order_ID, Order_Date, Customer_ID, Product_ID, Quantity,
                    Unit_Price, Discount_Pct, Total_SAR, Channel, City, Payment_Method
customers  (2000) : Customer_ID, Gender, Age, City, Signup_Date
                    (لا أسماء ولا بريد إلكتروني — البيانات الشخصية غير موجودة في القاعدة)
products     (34) : Product_ID, Product_Name, Category, Unit_Price, Unit_Cost
returns     (400) : Return_ID, Order_ID, Return_Date, Reason, Refund_Amount

═══ قواعد إلزامية ═══
1. الإيراد = SUM(Total_SAR) وليس Unit_Price * Quantity (يتجاهل الخصم).
2. الربح = SUM(Gross_Profit_SAR) — محسوب مسبقاً، لا تعد حسابه.
3. التواريخ نصية: استخدم substr(Order_Date,1,4) للسنة، substr(Order_Date,1,7) للشهر.
4. نطاق البيانات: __FIRST__ إلى __LAST__ فقط. لا توجد بيانات قبل هذا النطاق أو بعده.
5. معدل الإرجاع = 100.0 * SUM(Is_Returned) / COUNT(*).
6. صافي الإيراد = SUM(Total_SAR) - SUM(COALESCE(Refund_Amount, 0)).
7. اربط العميل عبر Customer_ID مع جدول customers لبيانات العمر والجنس.
8. استخدم ROUND(...,2) على كل قيمة مالية.
9. جدول customers فيه Age قد تكون NULL — استخدم WHERE Age IS NOT NULL عند حسابها.

10. ★ المرتجعات: Gross_Profit_SAR يتجاهل المرتجعات تماماً.
    عند أي سؤال عن الربح أو الأداء المالي، احسب المقياسين معاً في نفس الاستعلام:
      الربح الإجمالي : SUM(Gross_Profit_SAR)
      الربح الصافي   : SUM(Gross_Profit_SAR) - SUM(COALESCE(Refund_Amount,0))
    واذكر الاثنين في إجابتك. إن اختلف الترتيب بينهما، نبّه على ذلك صراحةً.

11. ★ معدل تآكل الربح بالمرتجعات مقياس إداري مهم:
      100.0 * SUM(COALESCE(Refund_Amount,0)) / SUM(Gross_Profit_SAR)
    أضفه عند مقارنة أداء المدن أو الفئات أو القنوات — الفروق بينها ذات دلالة.
"""
SCHEMA_DESCRIPTION = (
    SCHEMA_DESCRIPTION.replace("__ORDERS__", str(ORDERS))
    .replace("__FIRST__", FIRST_DATE)
    .replace("__LAST__", LAST_DATE)
)


TOOLS = [
    {
        "name": "run_sql",
        "description": (
            "ينفّذ استعلام SELECT على قاعدة بيانات مبيعات NoorTrade ويعيد النتيجة كجدول. "
            "استخدم هذه الأداة لكل سؤال يتطلب رقماً أو حقيقة من البيانات. "
            "لا تخمّن أي رقم أبداً — نفّذ استعلاماً. "
            "يُسمح بـ SELECT فقط؛ أي أمر تعديل سيُرفض. "
            "إن أعاد الاستعلام خطأً، اقرأ رسالة الخطأ وصحّح الاستعلام وأعد المحاولة."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "sql": {
                    "type": "string",
                    "description": "استعلام SELECT صالح بلغة SQLite.",
                },
                "purpose": {
                    "type": "string",
                    "description": "A short ENGLISH sentence explaining what this query measures. Always English, never Arabic — this goes to a technical log.",
                },
            },
            "required": ["sql", "purpose"],
        },
    }
]


def run_sql(sql: str, purpose: str = "") -> str:
    """Run one read-only SELECT. `purpose` is never used at runtime: it forces
    the model to state intent before acting and makes the trace readable."""
    s = get_settings()
    return run_select(
        sql,
        s.db_path,
        timeout_s=s.query_timeout_s,
        max_rows=s.max_rows,
        max_chars=s.max_chars,
    )


_REGISTRY = {"run_sql": run_sql}


def execute_tool(name: str, args: dict) -> str:
    fn = _REGISTRY.get(name)
    if fn is None:
        return f"ERROR: no tool named '{name}'. Available tools: {list(_REGISTRY)}"
    if not isinstance(args, dict):
        return f"ERROR: bad arguments for tool '{name}': expected an object"
    try:
        return fn(**args)
    except TypeError as e:
        return f"ERROR: bad arguments for tool '{name}': {e}"
