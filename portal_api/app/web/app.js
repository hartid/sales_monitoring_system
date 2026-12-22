const root = document.querySelector("#root"),
  notice = document.querySelector("#notice");
const titles = {
  overview: "Обзор продаж",
  "top-products": "Товары",
  categories: "Категории",
  brands: "Бренды",
  shops: "Магазины",
  segments: "Сегменты",
  sellers: "Продавцы",

  users: "Пользователи",
  requests: "Заявки магазинов",
  mine: "Мои магазины",
  profile: "Профиль",
};
const labels = {
  name: "Название",
  orders: "Заказы",
  shop_id: "Магазин",
  seller_id: "Продавец",
  product_id: "Товар",
  units: "Штук",
  day: "Дата",
  region: "Регион",
  segment: "Сегмент",
  avg_check: "Средний чек",
  cost: "Себестоимость",
  profit: "Прибыль",
  commission: "Комиссия",
  revenue: "Выручка",
  brand: "Бренд",
  category: "Категория",
};
const roles = {
  admin: "Администратор",
  tech: "Инженер",
  shop_owner: "Владелец",
  analyst: "Аналитик",
};
const statuses = {
  pending: "На рассмотрении",
  active: "Активен",
  rejected: "Отклонено",
  revoked: "Доступ отозван",
};
const esc = (v) =>
  String(v ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
const btn = (action, title, cls = "") =>
  '<button type="button" class="' +
  cls +
  '" data-action="' +
  action +
  '">' +
  title +
  "</button>";
const input = (name, title, type = "text", extra = "required") =>
  "<label>" +
  title +
  '<input name="' +
  name +
  '" type="' +
  type +
  '" ' +
  extra +
  "></label>";
const submit = (t) => '<button class="primary">' + t + "</button>";
const form = (name, body, action, cls = "") =>
  '<form id="' +
  name +
  '" class="' +
  cls +
  '">' +
  body +
  submit(action) +
  "</form>";
const logo = '<b class="logo">Контур</b>';
let searchEmail = "";
let session,
  page,
  generation = 0,
  filters = {},
  offset = 0,
  status = "",
  records = [],
  image,
  timer,
  refreshing;
function toast(t) {
  notice.textContent = t;
  clearTimeout(timer);
  timer = setTimeout(() => (notice.textContent = ""), 5500);
}
async function api(path, body, retry = true) {
  const auth = session;
  const res = await fetch("/api/" + path, {
    method: body ? "POST" : "GET",
    headers: {
      "Content-Type": "application/json",
      ...(auth ? { Authorization: "Bearer " + auth.access_token } : {}),
    },
    body: JSON.stringify(body),
    cache: "no-store",
  });
  if (res.status === 401 && auth && retry) {
    if (auth === session) {
      refreshing ??= api(
        "auth/refresh",
        { refresh_token: auth.refresh_token },
        false,
      ).finally(() => (refreshing = null));
      try {
        const next = await refreshing;
        if (session === auth) session = next;
      } catch (e) {
        if (session === auth) login();
        throw e;
      }
    }
    if (session?.user.id === auth.user.id) return api(path, body, false);
  }
  if (res.ok && res.headers.get("content-type")?.includes("image/png"))
    return res.blob();
  const data = await res
    .json()
    .catch(() => ({ detail: "Ошибка сервиса " + res.status }));
  if (!res.ok)
    throw Error(
      Array.isArray(data.detail)
        ? data.detail.map((d) => d.msg).join("; ")
        : data.detail,
    );
  return data;
}
function clear() {
  generation++;
  if (image) URL.revokeObjectURL(image);
  image = null;
  records = [];
}
function login(register = false) {
  clear();
  session = null;
  filters = {};
  offset = 0;
  status = "";
  root.innerHTML =
    '<div class="login">' +
    logo +
    "<h1>" +
    (register ? "Запрос доступа" : "Вход в систему") +
    "</h1>" +
    form(
      register ? "register" : "login",
      input("email", "Электронная почта", "email") +
        input("password", "Пароль", "password") +
        (register
          ? '<small>От 8 символов, буквы и цифры</small><label>Роль<select name="role"><option value="shop_owner">Владелец магазина</option><option value="analyst">Аналитик</option></select></label><label>Обоснование<textarea required minlength="10" name="justification"></textarea></label>'
          : ""),
      register ? "Отправить заявку" : "Войти",
    ) +
    "<br>" +
    btn(
      register ? "logout" : "register",
      register ? "Ко входу" : "Запросить доступ",
    ) +
    "</div>";
}
function table(rows) {
  if (!rows.length) return "<p>Нет данных за выбранный период</p>";
  const keys = Object.keys(rows[0]);
  return (
    "<table><thead><tr>" +
    keys.map((k) => "<th>" + esc(labels[k] || k) + "</th>").join("") +
    "</tr></thead><tbody>" +
    rows
      .map(
        (r) =>
          "<tr>" +
          keys
            .map(
              (k) =>
                "<td>" +
                esc(
                  typeof r[k] === "number"
                    ? r[k].toLocaleString("ru-RU")
                    : r[k],
                ) +
                "</td>",
            )
            .join("") +
          "</tr>",
      )
      .join("") +
    "</tbody></table>"
  );
}
function ranking(rows) {
  const top = [...rows]
    .filter((r) => Number.isFinite(r.revenue))
    .sort((a, b) => b.revenue - a.revenue)
    .slice(0, 5);
  if (!top.length) return "";
  const max = Math.max(1, ...top.map((r) => Math.abs(r.revenue)));
  return (
    "<h2>Лидеры по выручке</h2>" +
    top
      .map(
        (r) =>
          '<div class="ranking"><strong>' +
          esc(
            r.name ||
              [r.segment, r.region].filter(Boolean).join(" · ") ||
              r.shop_id ||
              "Без названия",
          ) +
          '</strong><div><i style="width:' +
          (100 * Math.abs(r.revenue)) / max +
          "%;background:" +
          (r.revenue < 0 ? "#ba5143" : "#028371") +
          '"></i></div><b>' +
          esc(r.revenue.toLocaleString("ru-RU")) +
          "</b></div>",
      )
      .join("") +
    "<br>"
  );
}
function chart(rows) {
  if (!rows.length) return "";
  const max = Math.max(1, ...rows.map((r) => Math.abs(r.revenue)));
  const w = 940 / rows.length;
  return (
    '<h2>Выручка по дням</h2><svg viewBox="0 0 940 190" role="img" aria-label="Выручка по дням">' +
    rows
      .map((r, i) => {
        const h = (85 * r.revenue) / max;
        return (
          '<rect x="' +
          (i * w + w * 0.1) +
          '" width="' +
          w * 0.8 +
          '" y="' +
          (90 - Math.max(h, 0)) +
          '" height="' +
          Math.abs(h) +
          '" rx="2" fill="' +
          (h < 0 ? "#d45646" : "#009d87") +
          '"><title>' +
          esc(r.day) +
          " · " +
          r.revenue +
          "</title></rect>"
        );
      })
      .join("") +
    '<path d="M0 90H940" stroke="#aac"/></svg><div class="axis"><small>' +
    esc(rows[0].day) +
    "</small><small>" +
    esc(rows.at(-1).day) +
    "</small></div>"
  );
}
function download() {
  const keys = Object.keys(records[0]);
  function cell(v) {
    let s = String(v ?? "");
    if (typeof v === "string" && /^[\s]*[=+@-]/.test(s)) s = "'" + s;
    return '"' + s.replaceAll('"', '""') + '"';
  }
  const csv = [
    keys.map((k) => labels[k] || k),
    ...records.map((r) => keys.map((k) => r[k])),
  ]
    .map((row) => row.map(cell).join(";"))
    .join("\r\n");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(
    new Blob(["\uFEFF", csv], { type: "text/csv;charset=utf-8" }),
  );
  a.download = page + ".csv";
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
function management(rows) {
  const mine = page === "mine";
  return (
    (mine
      ? "<section>" +
        form(
          "shop",
          input("name", "Название магазина") +
            input("description", "Описание", "text", ""),
          "Подать заявку",
          "row",
        ) +
        "</section>"
      : form(
          "status",
          '<label>Статус<select name="status"><option value="">Все</option>' +
            Object.entries(statuses)
              .map(
                ([k, v]) =>
                  '<option value="' +
                  k +
                  '" ' +
                  (status === k ? "selected" : "") +
                  ">" +
                  v +
                  "</option>",
              )
              .join("") +
            "</select></label>" +
            (page === "users"
              ? input(
                  "q",
                  "Поиск по почте",
                  "search",
                  'value="' + esc(searchEmail) + '"',
                )
              : ""),
          "Показать",
          "row",
        )) +
    (rows
      .map((r) => {
        const action = (key, t) => btn("decision:" + r.id + ":" + key, t);
        const actions = mine
          ? r.status === "active"
            ? action("rotate-key", "Перевыпустить ключ")
            : ""
          : r.status === "pending"
            ? (page === "users"
                ? '<label>Выдать роль<select name="role">' +
                  ["analyst", "shop_owner"]
                    .map(
                      (k) =>
                        '<option value="' +
                        k +
                        '" ' +
                        (r.requested_role === k ? "selected" : "") +
                        ">" +
                        roles[k] +
                        "</option>",
                    )
                    .join("") +
                  "</select></label><br>"
                : "") +
              action("approve", "Одобрить") +
              " " +
              action("reject", "Отклонить")
            : r.status === "active" && !["admin", "tech"].includes(r.role)
              ? action("revoke", "Отозвать доступ")
              : "";
        return (
          "<article><span>" +
          statuses[r.status] +
          "</span><h2>" +
          esc(r.name || r.email) +
          "</h2>" +
          esc(r.owner_email || roles[r.role || r.requested_role]) +
          (r.shop_id ? " · ID " + r.shop_id : "") +
          "<p>" +
          esc(r.description || r.justification || r.decision_reason) +
          "</p><small>" +
          esc(r.decision_reason) +
          " · " +
          esc((r.created_at || r.requested_at)?.slice(0, 10)) +
          "</small><br>" +
          actions +
          "</article>"
        );
      })
      .join("") || "<p>Заявок нет</p>") +
    (offset ? btn("prev", "Назад") : "") +
    (!mine && rows.length === 25 ? btn("next", "Далее") : "")
  );
}
const resource = () =>
  page === "mine" ? "shops" : page === "users" ? "admin/users" : "admin/shops";
async function show(target) {
  clear();
  const id = generation,
    role = session.user.role;
  const pages = [
    ...(role === "tech" ? [] : Object.keys(titles).slice(0, 7)),

    ...(role === "admin"
      ? ["users", "requests"]
      : role === "shop_owner"
        ? ["mine"]
        : []),
    "profile",
  ];
  page = target || pages[0];
  root.innerHTML =
    "<aside>" +
    logo +
    pages
      .map((k) => btn("go:" + k, titles[k], k === page ? "on" : ""))
      .join("") +
    "<small>" +
    roles[role] +
    "<br>" +
    esc(session.user.email) +
    "</small>" +
    btn("logout", "Выйти") +
    "</aside><main><h1>" +
    titles[page] +
    '</h1><div id="body">Загрузка…</div></main>';
  const box = document.querySelector("#body");
  try {
    if (page === "profile") {
      box.innerHTML =
        "<section>" +
        form(
          "password",
          input("old_password", "Текущий пароль", "password") +
            input("new_password", "Новый пароль", "password"),
          "Сменить пароль",
        ) +
        "</section>";
      if (role === "admin") {
        box.insertAdjacentHTML("afterbegin", '<div id="storage"></div>');
        storage();
      }
      return;
    }
    if (["users", "requests", "mine"].includes(page)) {
      const rows = await api(
        resource() +
          (page === "mine"
            ? ""
            : "?limit=25&offset=" +
              offset +
              (status ? "&status=" + status : "") +
              (page === "users"
                ? "&q=" + encodeURIComponent(searchEmail)
                : "")),
      );
      if (id === generation) box.innerHTML = management(rows);
      return;
    }
    const product = [
      "overview",
      "top-products",
      "brands",
      "categories",
    ].includes(page);
    const field = (k, t, type = "text") =>
      input(k, t, type, 'value="' + esc(filters[k]) + '"');
    box.innerHTML =
      form(
        "filters",
        field("date_from", "С", "date") +
          field("date_to", "По", "date") +
          field("shop_ids", "ID магазинов через запятую") +
          (product
            ? field("brand", "Бренд") + field("category", "Категория")
            : ""),
        "Применить",
        "row",
      ) +
      btn("reset", "Сбросить фильтры") +
      '<div id="results">Загрузка…</div>';
    const query = new URLSearchParams();
    for (const [k, v] of new FormData(box.querySelector("form")))
      for (const s of v.split(",")) if (s.trim()) query.append(k, s.trim());
    const data = await api("analytics/" + page + "?" + query);
    if (id !== generation) return;
    records = data.daily || data.items;
    const scope = [...query]
      .filter(([key]) => !key.startsWith("date_"))
      .map(
        ([k, v]) =>
          (({ shop_ids: "Магазин", category: "Категория", brand: "Бренд" })[
            k
          ] || k) +
          " · " +
          v,
      )
      .join(" / ");
    const board = "sales-overview";
    box.querySelector("#results").innerHTML =
      '<div class="row">' +
      esc(data.date_from) +
      " — " +
      esc(data.date_to) +
      "<small>" +
      esc(scope) +
      "</small>" +
      (records.length
        ? btn("csv", "Скачать CSV") + btn("print", "Печать / PDF")
        : "") +
      (role === "shop_owner" || page !== "overview"
        ? ""
        : btn("snapshot:" + board, "Grafana · 7 дней")) +
      "</div>" +
      '<div class="cards">' +
      Object.entries(data.kpis || {})
        .map(
          ([k, v]) =>
            "<article><small>" +
            esc(labels[k] || k) +
            "</small><strong>" +
            esc(v?.toLocaleString("ru-RU")) +
            "</strong></article>",
        )
        .join("") +
      "</div><section>" +
      (data.daily ? chart(data.daily) : ranking(records)) +
      table(records) +
      "</section>";
  } catch (e) {
    if (id === generation) {
      const dest = box.querySelector("#results") || box;
      dest.innerHTML =
        "<p>" + esc(e.message) + "</p>" + btn("go:" + page, "Повторить");
    }
  }
}
function volume(bytes) {
  return (bytes/1048576).toLocaleString("ru-RU",{maximumFractionDigits:2})+" МиБ";
}
async function storage(){
  const target=document.querySelector("#storage");
  try{
    const d=await api("history");
    const archive=d.sizes.demo_history;
    const rows=Object.entries(d.sizes).map(([k,v])=>({name:k,rowCount:v.rows,raw:volume(v.raw),disk:volume(v.disk)}));
    labels.rowCount="Строк"; labels.raw="Без сжатия"; labels.disk="На диске";
    target.innerHTML=(d.generate?'<section><h2>Продажи для аналитики</h2><p>В таблице продаж: '+(d.sizes.fact_sales?.rows||0).toLocaleString("ru-RU")+' строк. Обзор показывает только выбранные даты.</p>'+
      (d.demo_count?'<p>Добавлено учебных заказов: '+d.demo_count.toLocaleString("ru-RU")+'. Витрины обновляются каждые 30 секунд.</p>':
      d.demo_count===0?btn("salesdemo","Добавить 100 000 продаж","primary"):'<p>Генерация продаж доступна только в чистой демобазе Lite.</p>')+'</section>':"")+
      '<section><h2>Объём ClickHouse</h2>'+table(rows)+'</section>'+
      '<section><h2>Синтетическая история продаж</h2><p>Отдельный учебный набор за 2023–2024 годы. В показатели магазинов не входит.</p>'+
      '<p id="progress">'+(archive?archive.rows.toLocaleString("ru-RU")+" заказов · "+volume(archive.raw)+" без сжатия · "+volume(archive.disk)+" на диске":"История пока не создана")+'</p>'+
      (d.generate && (!archive || archive.raw<d.target)?btn("generate","Создать до 1 ГиБ без сжатия","primary"):"")+
      (d.groups.length?table(d.groups)+btn("print","Печать / PDF"):"")+'</section>';
  }catch(e){target.textContent=e.message}
}
async function generate(){
  if(!confirm("Будут созданы миллионы учебных заказов. Убедитесь, что на диске Docker свободно хотя бы 3 ГиБ. Продолжить?"))return;
  document.querySelector("#progress").nextElementSibling.disabled=true;
  const id=generation;
  const progress=document.querySelector("#progress");
  let stop=false;
  const cancel=document.createElement("button");
  cancel.textContent="Остановить после партии";
  cancel.onclick=()=>stop=true;
  progress.after(cancel);
  try{
    while(id===generation && !stop){
      const size=await api("history/batch",{});
      progress.textContent=size.rows.toLocaleString("ru-RU")+" заказов · "+volume(size.raw)+" без сжатия · "+volume(size.disk)+" на диске";
      if(size.raw>=1073741824)break;
      await new Promise(resolve=>setTimeout(resolve,300));
    }
  }finally{if(id===generation)await storage()}
}
async function snapshot(key) {
  const id = generation;
  const box = document.querySelector("#body");
  box.querySelector("#snapshot")?.remove();
  const panel = document.createElement("section");
  panel.id = "snapshot";
  panel.tabIndex = -1;
  panel.textContent = "Подготовка снимка Grafana…";
  box.prepend(panel);
  panel.focus();
  let blob;
  try {
    blob = await api("dashboards/" + key + "/snapshot");
  } catch (error) {
    panel.textContent = error.message;
    return;
  }
  if (id !== generation) return;
  if (image) URL.revokeObjectURL(image);
  image = URL.createObjectURL(blob);
  panel.innerHTML =
    '<p>Grafana · последние 7 дней · все магазины · фильтры таблицы не применяются</p><img alt="Grafana" src="' +
    image +
    '">';
}
async function run(button, fn) {
  button.disabled = true;
  try {
    await fn();
  } catch (e) {
    toast(e.message);
  } finally {
    button.disabled = false;
  }
}
root.onsubmit = (e) => {
  e.preventDefault();
  const f = e.target,
    data = Object.fromEntries(new FormData(f));
  run(e.submitter, async () => {
    switch (f.id) {
      case "login": {
        const user = await api("auth/login", data);
        if (!f.isConnected) return;
        session = user;
        return show();
      }
      case "filters":
        Object.assign(filters, data);
        return show(page);
      case "status":
        searchEmail = data.q || "";
        status = data.status;
        offset = 0;
        return show(page);
      case "shop":
        await api("shops", data);
        return show(page);
      default:
        toast(
          (
            await api(
              f.id === "register" ? "auth/register" : "auth/change-password",
              data,
            )
          ).message,
        );
        login();
    }
  });
};
root.onclick = (e) => {
  const b = e.target.closest("[data-action]");
  if (!b) return;
  const [action, arg, key] = b.dataset.action.split(":");
  run(b, async () => {
    switch (action) {
      case "reset":
        filters = {};
        return show(page);
      case "go":
        searchEmail = "";
        status = "";
        offset = 0;
        return show(arg);
      case "logout":
        return login();
      case "register":
        return login(true);
      case "csv":
        return download();
      case "print":
        return window.print();
      case "salesdemo":
        if(confirm("Добавить 100 000 учебных заказов за последние 7 дней в отчёты демо-магазина? Эта операция выполняется один раз.")){
          await api("history/sales",{});
          if(page==="profile") await storage();
        }
        return;
      case "generate":return generate();
      case "snapshot":
        return snapshot(arg);
      case "next":
      case "prev":
        offset += action === "next" ? 25 : -25;
        return show(page);
      case "decision": {
        const reason = ["reject", "revoke"].includes(key)
          ? prompt("Причина решения")
          : confirm("Подтвердить действие?")
            ? ""
            : null;
        if (reason === null) return;
        const current = page;
        const result = await api(
          resource() + "/" + arg + "/" + key,
          key === "approve" && page === "users"
            ? { role: b.closest("article").querySelector("select").value }
            : reason
              ? { reason }
              : {},
        );
        if (session && current === page) {
          toast(result.message || "Решение сохранено");
          return show(page);
        }
      }
    }
  });
};
login();
