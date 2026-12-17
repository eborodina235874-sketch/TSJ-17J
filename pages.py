"""HTML-страницы личного кабинета и админ-панели.

Шаблоны собраны здесь, чтобы app.py оставался про HTTP и базу данных.
Все данные экранируются: в HTML не попадает необработанный пользовательский
текст.
"""

from __future__ import annotations

from datetime import datetime
from html import escape
from typing import Iterable

BRAND = "ТСЖ «Волочаевская 17ж»"
PHONE = "8-900-000-00-02"

# Первый, простой вариант оплаты: выбор банка и переход на его сайт/приложение.
# Автоматическая отметка об оплате не требуется.
PAYMENT_BANKS = (
    ("Сбербанк", "https://online.sberbank.ru/"),
    ("Т-Банк", "https://www.tbank.ru/login"),
    ("ВТБ", "https://online.vtb.ru/"),
    ("Альфа-Банк", "https://click.alfabank.ru/"),
    ("Газпромбанк", "https://ib.online.gpb.ru/"),
    ("Почта Банк", "https://my.pochtabank.ru/login"),
    ("Росбанк", "https://online.rosbank.ru/"),
    ("Райффайзенбанк", "https://online.raiffeisen.ru/login/main"),
    ("Совкомбанк", "https://online.sovcombank.ru/"),
    ("Озон Банк", "https://bank.ozon.ru/"),
    ("МТС Банк", "https://online.mtsbank.ru/"),
    ("ЮMoney", "https://yoomoney.ru/"),
)


def _h(value: object) -> str:
    return escape(str(value) if value is not None else "")


def _fmt_dt(value: object) -> str:
    if not value:
        return ""
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt.astimezone().strftime("%d.%m.%Y %H:%M")
    except ValueError:
        return str(value)


def _format_date(value: object) -> str:
    if not value:
        return ""
    try:
        return datetime.fromisoformat(str(value)).strftime("%d.%m.%Y")
    except ValueError:
        return str(value)


def _format_money(value: object) -> str:
    try:
        return (
            f"{float(value):,.2f}"
            .replace(",", "\u00a0")
            .replace(".", ",")
            + " ₽"
        )
    except (TypeError, ValueError):
        return _h(value)


def _format_phone(value: object) -> str:
    """Телефон в виде +7-XXX-XXX-XX-XX, как на остальном сайте."""
    digits = "".join(ch for ch in str(value or "") if ch.isdigit())
    if len(digits) == 11 and digits.startswith("7"):
        return f"+7-{digits[1:4]}-{digits[4:7]}-{digits[7:9]}-{digits[9:11]}"
    return str(value or "")


def _consent_mark(consent: object) -> str:
    return "✓" if str(consent) in {"1", "True"} else "—"


def _format_display_apartment(value: object) -> str:
    """Квартира «38.1» показывается как есть, остальные — как в базе."""
    return str(value or "")


PRINT_ICON = (
    '<svg class="receipt-print-icon" viewBox="0 0 24 24" aria-hidden="true">'
    '<path d="M7 9V4h10v5M7 17H5a2 2 0 0 1-2-2v-4a2 2 0 0 1 '
    '2-2h14a2 2 0 0 1 2 2v4a2 2 0 0 1-2 2h-2M7 14h10v6H7z"/>'
    "</svg>"
)


def _receipt_print_link(receipt_id: object) -> str:
    return (
        '<a class="receipt-print" '
        f'href="/cabinet/receipts/{_h(receipt_id)}/file" '
        'target="_blank" rel="noopener" title="Печать" '
        f'aria-label="Печать квитанции">{PRINT_ICON}</a>'
    )


def _payment_bank_grid() -> str:
    return "".join(
        f'<a class="button button-ghost pay-bank" href="{_h(url)}" '
        f'target="_blank" rel="noopener">{_h(name)}</a>'
        for name, url in PAYMENT_BANKS
    )


def _payment_bank_menu() -> str:
    items = "".join(
        f'<a class="pay-dropdown-item" href="{_h(url)}" '
        f'target="_blank" rel="noopener">{_h(name)}</a>'
        for name, url in PAYMENT_BANKS
    )
    return f'<div class="pay-dropdown" id="pay-banks" hidden>{items}</div>'


def _layout(
    title: str,
    content: str,
    *,
    user: dict[str, object] | None = None,
    main_class: str = "account-main",
    extra_head: str = "",
) -> str:
    if user is None:
        account = (
            '<nav class="account-nav" aria-label="Навигация">'
            '<a class="account-link" href="/">На главную</a>'
            "</nav>"
        )
    else:
        role = (
            "Администратор"
            if user.get("is_admin")
            else f"ЛС {_h(user.get('login') or '—')}"
        )
        account = (
            f'<span class="account-user">{role}</span>'
            '<nav class="account-nav" aria-label="Навигация">'
            '<a class="account-link" href="/">На главную</a>'
            '<form class="logout-form" method="post" action="/logout">'
            '<button class="link-button" type="submit">Выйти</button>'
            "</form>"
            "</nav>"
        )

    return f"""<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{_h(title)} — {BRAND}</title>
  <link rel="icon" href="/static/favicon.svg" type="image/svg+xml">
  <link rel="icon" href="/static/favicon.ico" sizes="any">
  <link rel="icon" href="/static/icons/icon-192.png" type="image/png" sizes="192x192">
  <link rel="apple-touch-icon" href="/static/icons/apple-touch-icon.png">
  <link rel="stylesheet" href="/static/styles.css">
  {extra_head}
</head>
<body class="account-page">
  <header class="account-header">
    <div class="shell account-header-inner">
      <a class="brand-name" href="/">{BRAND}</a>
      <div class="account-actions">{account}</div>
    </div>
  </header>

  <main class="{_h(main_class)}">
    {content}
  </main>
</body>
</html>
"""


def _flash(kind: str | None, text: str | None) -> str:
    if not kind or not text:
        return ""
    return f'<p class="form-alert {_h(kind)}" role="status">{_h(text)}</p>'


def _field_error(errors: dict[str, str], name: str) -> str:
    error = errors.get(name)
    if not error:
        return ""
    return f'<span class="field-error">{_h(error)}</span>'


def _field(
    name: str,
    label: str,
    *,
    value: str = "",
    field_type: str = "text",
    errors: dict[str, str] | None = None,
    autocomplete: str | None = None,
    placeholder: str = "",
    inputmode: str | None = None,
    maxlength: int | None = None,
    required: bool = True,
    extra_attrs: str = "",
) -> str:
    errors = errors or {}
    attributes = [
        f'id="{_h(name)}"',
        f'name="{_h(name)}"',
        f'type="{_h(field_type)}"',
        f'value="{_h(value)}"',
    ]
    if autocomplete:
        attributes.append(f'autocomplete="{_h(autocomplete)}"')
    if placeholder:
        attributes.append(f'placeholder="{_h(placeholder)}"')
    if inputmode:
        attributes.append(f'inputmode="{_h(inputmode)}"')
    if maxlength:
        attributes.append(f'maxlength="{maxlength}"')
    if required:
        attributes.append("required")
    if extra_attrs:
        attributes.append(extra_attrs)
    if name in errors:
        attributes.append('aria-invalid="true"')
    return (
        f'<label class="field" for="{_h(name)}">'
        f"<span>{_h(label)}</span>"
        f'<input {" ".join(attributes)}>'
        f"{_field_error(errors, name)}"
        "</label>"
    )


def login_page(
    *,
    error: str | None = None,
    login_value: str = "",
    current_user: dict[str, object] | None = None,
) -> str:
    error_html = _flash("error", error)
    switch_html = ""
    if current_user is not None:
        target = "/admin" if current_user.get("is_admin") else "/cabinet"
        label = (
            "администратор"
            if current_user.get("is_admin")
            else f"житель, лицевой счёт {_h(current_user.get('login'))}"
        )
        switch_html = (
            '<p class="auth-note">'
            f"Вы вошли как {label}. "
            f'<a href="{target}">Продолжить</a> или войдите другим аккаунтом.'
            "</p>"
        )
    content = f"""
    <section class="auth-card">
      <p class="eyebrow">Личный кабинет</p>
      <h1>Вход</h1>
      {switch_html}
      <p class="auth-lead">Жители входят по лицевому счёту, пароль — телефон. Администратор — по логину admin.</p>
      {error_html}
      <form class="auth-form" method="post" action="/login">
        {_field("login", "№ лицевого счёта", value=login_value, autocomplete="username", inputmode="numeric", maxlength=10, placeholder="10 цифр")}
        {_field("password", "Телефон", field_type="tel", autocomplete="tel", inputmode="tel", placeholder="+7-908-000-00-00", extra_attrs="data-phone-input")}
        <button class="button button-primary" type="submit">Войти</button>
      </form>
      <p class="auth-alt">Ещё не зарегистрированы? <a href="/register">Зарегистрироваться</a></p>
    </section>
    """
    return _layout(
        "Вход",
        content,
        main_class="account-main auth-main",
        extra_head='<script src="/static/auth.js" defer></script>',
    )


def register_page(
    *,
    values: dict[str, str] | None = None,
    errors: dict[str, str] | None = None,
    error: str | None = None,
    current_user: dict[str, object] | None = None,
) -> str:
    values = values or {}
    errors = errors or {}
    consent = values.get("receipts_consent") == "1"
    email_hidden = "" if consent else " hidden"
    error_html = _flash("error", error)
    switch_html = ""
    if current_user is not None:
        target = "/admin" if current_user.get("is_admin") else "/cabinet"
        switch_html = (
            '<p class="auth-note">'
            "Сейчас вы вошли в другой аккаунт. Регистрация создаст новый "
            f'аккаунт и переключит на него. <a href="{target}">Продолжить без регистрации</a>.'
            "</p>"
        )
    content = f"""
    <section class="auth-card auth-card-wide">
      <p class="eyebrow">Личный кабинет</p>
      <h1>Регистрация жителя</h1>
      {switch_html}
      <p class="auth-lead">Один лицевой счёт — один аккаунт. Пароль — ваш телефон.</p>
      {error_html}
      <form class="auth-form" method="post" action="/register">
        {_field("login", "№ лицевого счёта", value=values.get("login", ""), errors=errors, autocomplete="username", inputmode="numeric", maxlength=10, placeholder="10 цифр")}
        {_field("phone", "Телефон", field_type="tel", value=values.get("phone", ""), errors=errors, autocomplete="tel", inputmode="tel", placeholder="+7-908-000-00-00", extra_attrs="data-phone-input")}
        <p class="field-hint">Телефон будет паролем для входа. Номер с 8 заменится на +7.</p>
        <label class="checkbox-row">
          <input id="receipts-consent" name="receipts_consent" type="checkbox" value="1"{' checked' if consent else ''}>
          <span>Получать квитанции по почте</span>
        </label>
        <label class="field" id="receipts-email-field" for="receipts-email"{email_hidden}>
          <span>Почта для квитанций</span>
          <input id="receipts-email" name="receipts_email" type="email" value="{_h(values.get('receipts_email', ''))}" autocomplete="email" placeholder="mail@example.ru">
          {_field_error(errors, "receipts_email")}
        </label>
        <button class="button button-primary" type="submit">Зарегистрироваться</button>
      </form>
      <p class="auth-alt">Уже есть аккаунт? <a href="/login">Войти</a></p>
    </section>
    """
    return _layout(
        "Регистрация",
        content,
        main_class="account-main auth-main",
        extra_head='<script src="/static/auth.js" defer></script>',
    )


def cabinet_page(
    user: dict[str, object],
    *,
    current_receipt: dict[str, object] | None = None,
    receipts: list[dict[str, object]] | None = None,
) -> str:
    apartment = _format_display_apartment(user.get("apartment")) or "—"
    receipt_list = receipts if receipts is not None else (
        [current_receipt] if current_receipt is not None else []
    )
    if current_receipt is None and receipt_list:
        current_receipt = receipt_list[0]
    receipt_html = ""
    if current_receipt is not None:
        receipt_id = _h(current_receipt.get("id"))
        period_label = _h(current_receipt.get("period_label"))
        is_archived = bool(
            receipt_list
            and str(receipt_list[0].get("id")) != str(current_receipt.get("id"))
        )
        back_html = (
            '<a class="button button-ghost cabinet-back-button" href="/cabinet">Назад</a>'
            if is_archived
            else ""
        )
        receipt_html = f"""
        <section class="cabinet-receipt">
          <div class="cabinet-receipt-tools">
            <div class="pay-menu">
              <button type="button" class="button button-primary" data-pay-toggle aria-controls="pay-banks" aria-expanded="false">Оплатить</button>
              {_payment_bank_menu()}
            </div>
            <div class="cabinet-receipt-toolbar">
              {back_html}
              {_receipt_print_link(current_receipt.get("id"))}
            </div>
          </div>
          <div class="receipt-viewer receipt-pdf" data-pdf-viewer data-pdf-url="/cabinet/receipts/{receipt_id}/file" title="Квитанция за {period_label}">
            <p class="receipt-pdf-loading">Загрузка квитанции…</p>
            <noscript><a href="/cabinet/receipts/{receipt_id}/file" target="_blank" rel="noopener">Открыть квитанцию</a></noscript>
          </div>
        </section>
        """
    if receipt_list:
        archive_items = "".join(
            '<a class="pay-dropdown-item" '
            f'href="/cabinet?receipt={_h(item.get("id"))}">'
            f'{_h(item.get("period_label"))}</a>'
            for item in receipt_list
        )
        archive_html = (
            '<div class="archive-menu">'
            '<button type="button" class="button button-ghost" '
            'data-receipts-toggle aria-controls="receipts-menu" '
            'aria-expanded="false">Архив квитанций</button>'
            '<div class="pay-dropdown archive-dropdown" id="receipts-menu" hidden>'
            f"{archive_items}</div></div>"
        )
    else:
        archive_html = ""
    content = f"""
    <section class="cabinet-info">
      <div class="cabinet-title-row">
        <div class="cabinet-heading">
          <h1 class="cabinet-title">Личный кабинет. Квартира {_h(apartment)}.</h1>
          <p class="cabinet-account">Лицевой счет {_h(user.get("login"))}</p>
        </div>
        <div class="cabinet-actions">
          <a class="button button-ghost cabinet-message-button" href="/cabinet/messages">Написать сообщение</a>
          <div class="cabinet-actions-row">
            {archive_html}
            <a class="button button-ghost cabinet-payments-button" href="/cabinet/payments">Мои платежи</a>
          </div>
        </div>
      </div>
    </section>
    {receipt_html}
    """
    return _layout(
        "Личный кабинет",
        content,
        user=user,
        extra_head=(
            '<script src="/static/pdf.min.js"></script>'
            '<script src="/static/receipt-viewer.js" defer></script>'
            '<script src="/static/cabinet.js" defer></script>'
        ),
    )


def cabinet_pay_page(
    user: dict[str, object],
    *,
    receipt: dict[str, object],
) -> str:
    banks = _payment_bank_grid()
    content = f"""
    <section class="account-hero">
      <p class="eyebrow"><a class="button button-ghost eyebrow-button" href="/cabinet">Личный кабинет</a></p>
      <h1>Оплата квитанции</h1>
    </section>
    <section class="panel pay-panel">
      <div class="pay-bank-grid">{banks}</div>
    </section>
    """
    return _layout(
        f"Оплата квитанции за {receipt.get('period_label')}", content, user=user
    )


def cabinet_payments_page(
    user: dict[str, object],
    *,
    payments: list[dict[str, object]],
) -> str:
    labels = {
        "utilities": "Содержание и КУ",
        "capital": "Кап. ремонт",
    }

    def payment_table(rows: list[dict[str, object]]) -> str:
        if not rows:
            return '<p class="empty-state">Платежей нет.</p>'
        # Для одной даты сначала показываем содержание и КУ, затем капремонт.
        ordered = sorted(
            rows,
            key=lambda item: 1
            if item.get("category") == "capital"
            else 0,
        )
        ordered.sort(
            key=lambda item: str(item.get("payment_date") or ""),
            reverse=True,
        )
        body = "".join(
            "<tr>"
            f'<td>{_h(labels.get(str(item.get("category")), ""))}</td>'
            f'<td>{_h("Банк" if item.get("bank") == "Банки" else (item.get("bank") or "—"))}</td>'
            f'<td class="payment-amount">{_h(_format_money(item.get("amount")))}</td>'
            f'<td class="payment-date">{_h(_format_date(item.get("payment_date")))}</td>'
            "</tr>"
            for item in ordered
        )
        return (
            '<div class="table-wrap payments-table-wrap"><table class="receipt-upload-table payments-table">'
            "<thead><tr><th></th><th>Банк</th><th>Сумма</th><th>Дата</th></tr></thead>"
            f"<tbody>{body}</tbody></table></div>"
        )

    content = f"""
    <section class="account-hero">
      <p class="eyebrow"><a class="button button-ghost eyebrow-button" href="/cabinet">Личный кабинет</a></p>
      <h1>Мои платежи</h1>
      <p class="payments-schedule">Платежи загружаются в приложение 1 раз в месяц 20-го числа.</p>
    </section>
    <section class="panel payments-panel">
      {payment_table(payments)}
    </section>
    """
    return _layout("Мои платежи", content, user=user)


def cabinet_messages_page(
    user: dict[str, object],
    *,
    messages: Iterable[dict[str, object]],
    flash_kind: str | None = None,
    flash_text: str | None = None,
) -> str:
    content = f"""
    <section class="account-hero">
      <p class="eyebrow"><a class="button button-ghost eyebrow-button" href="/cabinet">Личный кабинет</a></p>
      <h1>Сообщение</h1>
    </section>
    {_flash(flash_kind, flash_text)}
    <section class="panel">
      <h2>Новое сообщение</h2>
      <form class="stack-form" method="post" action="/cabinet/messages">
        <label class="field" for="message-body">
          <span>Сообщение</span>
          <textarea id="message-body" name="body" rows="4" maxlength="1000" required placeholder="Ваш вопрос или сообщение"></textarea>
        </label>
        <p class="message-note">Ваше сообщение будет доставлено в течение 24 часов. Если у Вас что-то срочное - позвоните в аварийно-диспетчерскую службу 8-900-000-00-02.</p>
        <button class="button button-primary" type="submit">Отправить сообщение</button>
      </form>
    </section>
    """
    return _layout("Сообщение", content, user=user)


def cabinet_receipts_page(
    user: dict[str, object],
    *,
    receipts: list[dict[str, object]],
) -> str:
    if receipts:
        items = "".join(
            '<article class="receipt-archive-item">'
            f'<h2>{_h(item.get("period_label"))}</h2>'
            '<div class="receipt-archive-actions">'
            f'<a class="button button-primary" href="/cabinet?receipt={_h(item.get("id"))}">Открыть</a>'
            f'{_receipt_print_link(item.get("id"))}'
            "</div>"
            "</article>"
            for item in receipts
        )
        receipts_html = f'<div class="receipt-archive-list">{items}</div>'
    else:
        receipts_html = '<p class="empty-state">Архив пуст.</p>'
    content = f"""
    <section class="account-hero">
      <p class="eyebrow"><a class="button button-ghost eyebrow-button" href="/cabinet">Личный кабинет</a></p>
      <h1>Архив квитанций</h1>
    </section>
    <section class="panel">
      {receipts_html}
    </section>
    """
    return _layout("Архив квитанций", content, user=user)



def admin_page(user: dict[str, object]) -> str:
    content = """
    <section class="account-hero">
      <p class="eyebrow">Админ-панель</p>
      <h1>Управление ТСЖ</h1>
    </section>
    <nav class="admin-menu" aria-label="Разделы админ-панели">
      <a class="admin-menu-button" href="/admin/announcements">Объявления</a>
      <a class="admin-menu-button" href="/admin/meter-readings">Показания</a>
      <a class="admin-menu-button" href="/admin/messages">Сообщения</a>
      <a class="admin-menu-button" href="/admin/downloads">Загрузки</a>
      <a class="admin-menu-button" href="/admin/mailings">Рассылки</a>
      <a class="admin-menu-button" href="/admin/users">База данных</a>
      <a class="admin-menu-button" href="/admin/profile">Профиль</a>
      <a class="admin-menu-button" href="/admin/contacts">Контакты</a>
    </nav>
    """
    return _layout("Админ-панель", content, user=user)


def admin_announcements_page(
    user: dict[str, object],
    *,
    announcements: list[dict[str, object]],
    flash_kind: str | None = None,
    flash_text: str | None = None,
) -> str:
    if announcements:
        parts = []
        for item in announcements:
            expires = item.get("expires_at")
            expiry_text = (
                f"до {_fmt_dt(expires)}" if expires else "без срока"
            )
            parts.append(
                '<article class="admin-announcement">'
                '<div class="admin-announcement-main">'
                f'<p>{_h(item.get("body"))}</p>'
                f'<p class="announcement-meta">Опубликовано {_h(_fmt_dt(item.get("created_at")))} · {_h(expiry_text)}</p>'
                "</div>"
                '<div class="announcement-controls">'
                '<form class="inline-form" method="post" '
                f'action="/admin/announcements/{_h(item.get("id"))}/delete">'
                '<button class="danger-button" type="submit">Удалить</button>'
                "</form>"
                "</div>"
                "</article>"
            )
        announcements_html = "".join(parts)
    else:
        announcements_html = '<p class="empty-state">Объявлений пока нет.</p>'

    content = f"""
    <section class="account-hero">
      <p class="eyebrow"><a class="button button-ghost eyebrow-button" href="/admin">Админ-панель</a></p>
      <h1>Объявления</h1>
    </section>
    {_flash(flash_kind, flash_text)}
    <section class="panel">
      <h2>Новое объявление</h2>
      <form class="stack-form" method="post" action="/admin/announcements">
        <label class="field" for="announcement-body">
          <span>Текст объявления</span>
          <textarea id="announcement-body" name="body" rows="4" maxlength="2000" required placeholder="Что нужно сообщить жителям"></textarea>
        </label>
        <div class="field">
          <span>Срок публикации</span>
          <div class="ttl-create-row">
            <input id="ttl-amount" name="ttl_amount" type="number" min="1" max="8760" value="24" required aria-label="Срок публикации">
            <select id="ttl-unit" name="ttl_unit" aria-label="Единица срока">
              <option value="hours">часов</option>
              <option value="days">дней</option>
            </select>
          </div>
        </div>
        <div class="form-actions">
          <button class="button button-primary" type="submit">Добавить объявление</button>
          <a class="button button-ghost" href="/admin/archive">Архив объявлений</a>
        </div>
      </form>
      <h3 class="subheading">Опубликованные</h3>
      <div class="admin-announcements">{announcements_html}</div>
    </section>
    """
    return _layout("Объявления", content, user=user)


def admin_messages_page(
    user: dict[str, object],
    *,
    messages: list[dict[str, object]],
) -> str:
    if messages:
        message_rows = "".join(
            "<tr>"
            f'<td>{_h(_fmt_dt(item.get("created_at")))}</td>'
            f'<td>{_h(item.get("login") or "—")}</td>'
            f'<td class="cell-message">{_h(item.get("body"))}</td>'
            "</tr>"
            for item in messages
        )
        messages_html = (
            '<div class="table-wrap"><table class="account-table">'
            "<thead><tr><th>Дата</th><th>Лицевой счёт</th><th>Сообщение</th></tr></thead>"
            f"<tbody>{message_rows}</tbody></table></div>"
        )
    else:
        messages_html = '<p class="empty-state">Сообщений пока нет.</p>'

    content = f"""
    <section class="account-hero">
      <p class="eyebrow"><a class="button button-ghost eyebrow-button" href="/admin">Админ-панель</a></p>
      <h1>Сообщения</h1>
    </section>
    <section class="panel">
      <h2>Сообщения жителей</h2>
      {messages_html}
    </section>
    """
    return _layout("Сообщения", content, user=user)


def admin_mailings_page(
    user: dict[str, object],
    *,
    recipients: list[dict[str, object]],
    values: dict[str, object] | None = None,
    errors: dict[str, str] | None = None,
    flash_kind: str | None = None,
    flash_text: str | None = None,
) -> str:
    values = values or {}
    errors = errors or {}
    if recipients:
        rows = []
        for item in recipients:
            apartment = _h(_format_display_apartment(item.get("apartment")))
            email = _h(item.get("email"))
            manual_id = item.get("manual_id")
            action = ""
            if manual_id:
                action = (
                    '<form class="inline-form" method="post" '
                    f'action="/admin/mailings/{_h(manual_id)}/delete" '
                    'data-confirm="Удалить адрес из журнала?">'
                    '<button class="danger-button" type="submit">Удалить</button>'
                    "</form>"
                )
            rows.append(
                "<tr>"
                f"<td>{apartment}</td>"
                f"<td>{email}</td>"
                f'<td class="mailing-actions">{action}</td>'
                "</tr>"
            )
        table_html = (
            '<div class="table-wrap"><table class="receipt-upload-table mailing-table">'
            "<thead><tr><th>№ кв.</th><th>Email</th><th></th></tr></thead>"
            f"<tbody>{''.join(rows)}</tbody></table></div>"
        )
    else:
        table_html = '<p class="empty-state">Адресов для рассылки пока нет.</p>'
    content = f"""
    <section class="account-hero">
      <p class="eyebrow"><a class="button button-ghost eyebrow-button" href="/admin">Админ-панель</a></p>
      <h1>Журнал рассылок</h1>
    </section>
    {_flash(flash_kind, flash_text)}
    <section class="panel">
      <h2>Добавить адрес вручную</h2>
      <form class="stack-form mailing-add-form" method="post" action="/admin/mailings/add">
        <div class="mailing-add-fields">
          {_field("apartment", "№ кв.", value=str(values.get("apartment") or ""), errors=errors, maxlength=5)}
          {_field("email", "Email", value=str(values.get("email") or ""), field_type="email", errors=errors, autocomplete="email", maxlength=120)}
        </div>
        <button class="button button-primary" type="submit">Добавить в журнал</button>
      </form>
    </section>
    <section class="panel">
      <h2>Адреса рассылки</h2>
      {table_html}
    </section>
    """
    return _layout("Журнал рассылок", content, user=user)


def admin_downloads_page(
    user: dict[str, object],
    *,
    folder_path: str = "",
    payment_file_path: str = "",
    error: str | None = None,
    flash_kind: str | None = None,
    flash_text: str | None = None,
    upload_history: list[dict[str, object]] | None = None,
) -> str:
    folder_text = (
        f'<code>{_h(folder_path)}</code>'
        if folder_path
        else '<span class="folder-empty">Не выбрана</span>'
    )
    payment_file_text = (
        f'<code>{_h(payment_file_path)}</code>'
        if payment_file_path
        else '<span class="folder-empty">Файл Excel не выбран</span>'
    )
    error_html = _flash("error", error)
    upload_form = (
        '<form class="inline-form" method="post" action="/admin/downloads/upload">'
        '<button class="button button-primary" type="submit">Загрузить</button>'
        "</form>"
        if folder_path or payment_file_path
        else ""
    )
    history = upload_history or []
    if history:
        history_rows = "".join(
            "<tr>"
            f'<td class="receipt-upload-kind">{_h(item.get("kind"))}</td>'
            f'<td>{_h(item.get("period_label"))}</td>'
            f'<td>{_h(_fmt_dt(item.get("uploaded_at")))}</td>'
            "</tr>"
            for item in history
        )
        history_html = (
            '<div class="table-wrap"><table class="receipt-upload-table">'
            "<thead><tr><th>Что загружаем</th><th>Период</th><th>Дата загрузки</th></tr></thead>"
            f"<tbody>{history_rows}</tbody></table></div>"
        )
    else:
        history_html = '<p class="empty-state">Загрузок пока нет.</p>'
    content = f"""
    <section class="account-hero downloads-hero">
      <p class="eyebrow"><a class="button button-ghost eyebrow-button" href="/admin">Админ-панель</a></p>
      <h1>Загрузки</h1>
    </section>
    {_flash(flash_kind, flash_text)}
    {error_html}
    <section class="panel downloads-panel downloads-folder-panel">
      <div class="downloads-folder-row">
        <p class="folder-path">{folder_text}</p>
        <div class="form-actions">
          <a class="button button-ghost" href="/admin/downloads/select-folder">Выбрать папку</a>
        </div>
      </div>
      <div class="downloads-folder-row">
        <p class="folder-path">{payment_file_text}</p>
        <div class="form-actions">
          <a class="button button-ghost" href="/admin/downloads/select-payment-file">Выбрать файл</a>
          {upload_form}
        </div>
      </div>
    </section>
    <section class="panel downloads-panel downloads-archive-panel">
      <h2>Архив загрузок</h2>
      {history_html}
    </section>
    """
    return _layout("Загрузки", content, user=user)


def admin_users_page(
    user: dict[str, object],
    *,
    residents: list[dict[str, object]],
    flash_kind: str | None = None,
    flash_text: str | None = None,
) -> str:
    pencil_icon = (
        '<svg class="row-icon" viewBox="0 0 20 20" aria-hidden="true">'
        '<path d="M13.4 3.6l3 3L7 16H4v-3l9.4-9.4zm.7-1.7a1 1 0 0 1 '
        "1.4 0l1.6 1.6a1 1 0 0 1 0 1.4l-1 1-3-3 1-1z\"/>"
        "</svg>"
    )
    trash_icon = (
        '<svg class="row-icon" viewBox="0 0 20 20" aria-hidden="true">'
        '<path d="M7.5 2h5M4 5h12M9 8.5v5M6.5 8.5v5M13.5 8.5v5'
        "M5 5l.8 11a2 2 0 0 0 2 1.9h4.4a2 2 0 0 0 2-1.9L15 5\"/>"
        "</svg>"
    )
    if residents:
        body_rows = "".join(
            f'<tr class="resident-row" data-id="{_h(item.get("id"))}">'
            f'<td class="cell-apartment">{_h(_format_display_apartment(item.get("apartment")))}</td>'
            f'<td class="cell-login">{_h(item.get("login"))}</td>'
            f'<td class="cell-phone">{_h(_format_phone(item.get("phone")))}</td>'
            f'<td class="cell-email">{_h(item.get("receipts_email") or "—")}</td>'
            f'<td class="cell-consent">{_consent_mark(item.get("receipts_consent"))}</td>'
            '<td class="cell-actions">'
            f'<button class="row-action row-edit" type="button" title="Редактировать">{pencil_icon}</button>'
            f'<button class="row-action row-delete" type="button" title="Удалить">{trash_icon}</button>'
            "</td>"
            "</tr>"
            for item in residents
        )
        table_html = (
            '<div class="table-wrap"><table class="account-table residents-table">'
            "<thead><tr><th>№кв.</th><th>лиц.счет</th>"
            "<th>Телефон</th><th>email</th>"
            '<th title="Согласие на квитанции">Согл.</th>'
            "<th></th></tr></thead>"
            f"<tbody>{body_rows}</tbody></table></div>"
        )
    else:
        table_html = '<p class="empty-state">Зарегистрированных жителей пока нет.</p>'

    content = f"""
    <section class="account-hero">
      <p class="eyebrow"><a class="button button-ghost eyebrow-button" href="/admin">Админ-панель</a></p>
      <h1>База данных жителей</h1>
    </section>
    {_flash(flash_kind, flash_text)}
    <section class="panel">
      <p class="form-status" id="residents-status" role="status" hidden></p>
      {table_html}
    </section>
    """
    return _layout(
        "База данных жителей",
        content,
        user=user,
        extra_head='<script src="/static/admin-users.js" defer></script>',
    )


def _contact_form_fields(
    values: dict[str, object],
    errors: dict[str, str],
) -> str:
    return f"""
        <label class="field contact-field-role">
          <span>Название</span>
          <input name="role" type="text" value="{_h(values.get("role") or "")}" maxlength="120" required>
          {_field_error(errors, "role")}
        </label>
        <label class="field contact-field-name">
          <span>Имя / уточнение</span>
          <input name="name" type="text" value="{_h(values.get("name") or "")}" maxlength="160">
          {_field_error(errors, "name")}
        </label>
        <label class="field contact-field-phones">
          <span>Телефоны</span>
          <textarea name="phones" rows="3" required placeholder="Один телефон в строке, например:&#10;8-900-000-00-04&#10;8-900-000-00-02">{_h(values.get("phones") or "")}</textarea>
          {_field_error(errors, "phones")}
        </label>
    """


def admin_contacts_page(
    user: dict[str, object],
    *,
    contacts: list[dict[str, object]],
    flash_kind: str | None = None,
    flash_text: str | None = None,
    values: dict[str, object] | None = None,
    errors: dict[str, str] | None = None,
) -> str:
    values = values or {}
    errors = errors or {}
    if contacts:
        rows = []
        for contact in contacts:
            contact_id = _h(contact.get("id"))
            name = str(contact.get("name") or "")
            name_html = (
                f'<span class="contact-admin-name">{_h(name)}</span>'
                if name
                else ""
            )
            phones = "<br>".join(
                f'<a class="admin-contact-phone" href="tel:{_h(phone.get("tel"))}">'
                f'{_h(phone.get("phone"))}</a>'
                for phone in contact.get("phones", [])
            )
            rows.append(
                "<tr>"
                f'<td><strong>{_h(contact.get("role"))}</strong>{name_html}</td>'
                f"<td>{phones or '—'}</td>"
                '<td class="contact-actions-cell">'
                f'<a class="button button-ghost" href="/admin/contacts/{contact_id}">Редактировать</a>'
                f'<form class="inline-form" method="post" action="/admin/contacts/{contact_id}/delete" data-confirm="Удалить контакт?">'
                '<button class="danger-button" type="submit">Удалить</button>'
                "</form>"
                "</td>"
                "</tr>"
            )
        table_html = (
            '<div class="table-wrap"><table class="account-table contacts-admin-table">'
            "<thead><tr><th>Контакт</th><th>Телефоны</th><th></th></tr></thead>"
            f"<tbody>{''.join(rows)}</tbody></table></div>"
        )
    else:
        table_html = '<p class="empty-state">Контактов пока нет.</p>'

    errors_html = (
        '<p class="form-alert error" role="alert">Проверьте поля формы.</p>'
        if errors
        else ""
    )
    content = f"""
    <section class="account-hero">
      <p class="eyebrow"><a class="button button-ghost eyebrow-button" href="/admin">Админ-панель</a></p>
      <h1>Контакты</h1>
    </section>
    {_flash(flash_kind, flash_text)}
    {errors_html}
    <section class="panel">
      <h2>Добавить контакт</h2>
      <form class="stack-form contact-form" method="post" action="/admin/contacts">
        {_contact_form_fields(values, errors)}
        <div class="form-actions">
          <button class="button button-primary" type="submit">Добавить</button>
        </div>
      </form>
    </section>
    <section class="panel">
      <h2>Список контактов</h2>
      {table_html}
    </section>
    """
    return _layout(
        "Контакты",
        content,
        user=user,
        extra_head='<script src="/static/admin-contacts.js" defer></script>',
    )


def admin_contact_edit_page(
    user: dict[str, object],
    *,
    contact: dict[str, object],
    flash_kind: str | None = None,
    flash_text: str | None = None,
    values: dict[str, object] | None = None,
    errors: dict[str, str] | None = None,
) -> str:
    if values is None:
        values = {
            "role": contact.get("role") or "",
            "name": contact.get("name") or "",
            "phones": "\n".join(
                str(phone.get("phone") or "")
                for phone in contact.get("phones", [])
            ),
        }
    errors = errors or {}
    errors_html = (
        '<p class="form-alert error" role="alert">Проверьте поля формы.</p>'
        if errors
        else ""
    )
    contact_id = _h(contact.get("id"))
    content = f"""
    <section class="account-hero">
      <p class="eyebrow"><a class="button button-ghost eyebrow-button" href="/admin">Админ-панель</a></p>
      <h1>Редактировать контакт</h1>
    </section>
    {_flash(flash_kind, flash_text)}
    {errors_html}
    <section class="panel">
      <form class="stack-form contact-form" method="post" action="/admin/contacts/{contact_id}">
        {_contact_form_fields(values, errors)}
        <div class="form-actions">
          <button class="button button-primary" type="submit">Сохранить</button>
        </div>
      </form>
      <form class="contact-delete-form" method="post" action="/admin/contacts/{contact_id}/delete" data-confirm="Удалить контакт?">
        <button class="danger-button" type="submit">Удалить контакт</button>
      </form>
    </section>
    """
    return _layout(
        "Редактировать контакт",
        content,
        user=user,
        extra_head='<script src="/static/admin-contacts.js" defer></script>',
    )


def admin_profile_page(
    user: dict[str, object],
    flash_kind: str | None = None,
    flash_text: str | None = None,
    *,
    min_password_length: int = 6,
    max_password_length: int = 128,
) -> str:
    email = str(user.get("receipts_email") or "")
    content = f"""
    <section class="account-hero">
      <p class="eyebrow"><a class="button button-ghost eyebrow-button" href="/admin">Админ-панель</a></p>
      <h1>Профиль администратора</h1>
    </section>
    {_flash(flash_kind, flash_text)}
    <section class="panel profile-panel">
      <form class="stack-form profile-form" method="post" action="/admin/profile">
        <label class="field">
          <span>Логин</span>
          <input type="text" value="{_h(user.get("login"))}" disabled>
        </label>
        <label class="field">
          <span>Почта</span>
          <input name="receipts_email" type="email" value="{_h(email)}" placeholder="mail@example.ru">
        </label>
        <label class="field">
          <span>Текущий пароль</span>
          <input name="current_password" type="text" autocomplete="off" required>
        </label>
        <label class="field">
          <span>Новый пароль</span>
          <input name="new_password" type="text" autocomplete="off" minlength="{min_password_length}" maxlength="{max_password_length}">
        </label>
        <div class="form-actions">
          <button class="button button-primary" type="submit">Сохранить</button>
        </div>
      </form>
    </section>
    """
    return _layout("Профиль администратора", content, user=user)



def archive_page(
    user: dict[str, object],
    *,
    announcements: list[dict[str, object]],
) -> str:
    now = datetime.now().astimezone()
    items: list[str] = []
    for item in announcements:
        status_text = "Активно"
        status_class = "active"
        if item.get("deleted_at"):
            status_text = "Удалено"
            status_class = "deleted"
        elif item.get("expires_at"):
            try:
                expires = datetime.fromisoformat(
                    str(item["expires_at"]).replace("Z", "+00:00")
                ).astimezone()
            except ValueError:
                expires = None
            if expires is not None and expires <= now:
                status_text = "Истекло"
                status_class = "expired"
            elif expires is not None:
                status_text = f"Активно до {_fmt_dt(item.get('expires_at'))}"
        items.append(
            '<article class="archive-item">'
            "<header>"
            f'<time>{_h(_fmt_dt(item.get("created_at")))}</time>'
            f'<span class="archive-status {status_class}">{_h(status_text)}</span>'
            "</header>"
            f'<p>{_h(item.get("body"))}</p>'
            "</article>"
        )
    if items:
        archive_html = '<div class="archive-list">' + "".join(items) + "</div>"
    else:
        archive_html = '<p class="empty-state">В архиве пока нет объявлений.</p>'

    content = f"""
    <section class="account-hero">
      <p class="eyebrow"><a class="button button-ghost eyebrow-button" href="/admin">Админ-панель</a></p>
      <h1>Архив объявлений</h1>
    </section>
    <section class="panel">
      {archive_html}
    </section>
    """
    return _layout("Архив объявлений", content, user=user)


def readings_page(
    user: dict[str, object],
    *,
    rows: list[dict[str, object]],
) -> str:
    def value_text(value: object) -> str:
        if value is None or value == "":
            return "—"
        try:
            return f"{float(value):g}".replace(".", ",")
        except (TypeError, ValueError):
            return _h(value)

    if rows:
        body_rows = "".join(
            "<tr>"
            f'<td>{_h(_fmt_dt(item.get("submitted_at")).split(" ")[0])}</td>'
            f'<td>{_h(item.get("apartment"))}</td>'
            f'<td>{value_text(item.get("electricity"))}</td>'
            f'<td>{value_text(item.get("cold_water"))}</td>'
            f'<td>{value_text(item.get("hot_water"))}</td>'
            f'<td>{value_text(item.get("gas"))}</td>'
            "</tr>"
            for item in rows
        )
        table_html = (
            '<div class="table-wrap"><table class="account-table readings-table">'
            "<thead><tr><th>Дата</th><th>Квартира</th><th>Электро</th>"
            "<th>ХВ</th><th>ГВ</th><th>Газ</th></tr></thead>"
            f"<tbody>{body_rows}</tbody></table></div>"
        )
    else:
        table_html = '<p class="empty-state">Показаний пока нет.</p>'

    content = f"""
    <section class="account-hero">
      <p class="eyebrow"><a class="button button-ghost eyebrow-button" href="/admin">Админ-панель</a></p>
      <h1>Показания жителей</h1>
    </section>
    <section class="panel">
      <div class="form-actions">
        <a class="button button-primary" id="download-readings" href="/admin/meter-readings.xlsx" download>Скачать Excel</a>
      </div>
      <p class="form-status" id="download-status" role="status" hidden></p>
      {table_html}
    </section>
    """
    return _layout(
        "Показания жителей",
        content,
        user=user,
        extra_head='<script src="/static/admin-download.js" defer></script>',
    )


def forbidden_page(user: dict[str, object]) -> str:
    content = """
    <section class="auth-card">
      <p class="eyebrow">Доступ закрыт</p>
      <h1>Только для администратора</h1>
      <p class="auth-lead">Эта страница доступна администратору ТСЖ.</p>
      <p><a class="button button-primary" href="/cabinet">В личный кабинет</a></p>
    </section>
    """
    return _layout("Доступ закрыт", content, user=user, main_class="account-main auth-main")
