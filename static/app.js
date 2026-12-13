const path = location.pathname, id = path.split('/')[2];
const view = document.querySelector('section'), nav = document.querySelector('nav');
const errorBox = document.querySelector('[role=alert]');
const esc = value => String(value).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');
const date = row => new Date(row.queried_at.replace(' ','T')+'Z').toLocaleString('ru-RU');
const temp = row => `${row.temperature > 0 ? '+' : ''}${row.temperature}°C`;
const showError = err => errorBox.textContent = err.message;

async function api(url, method='GET', data) {
  const res = await fetch('/api/'+url, {method, headers:{'Content-Type':'application/json'}, body:JSON.stringify(data)});
  if (res.status === 401 && path !== '/login') location.replace('/login');
  const result = await res.json();
  if (!res.ok) throw new Error(result.error);
  return result;
}

function submitTo(url, method, after) {
  const form = view.querySelector('form');
  form.onsubmit = async event => {
    event.preventDefault();
    const button = form.querySelector('button');
    button.disabled = true;
    errorBox.textContent = '';
    try {
      const result = await api(url, method, Object.fromEntries(new FormData(form)));
      location.href = after(result);
    } catch (err) { showError(err); button.disabled = false; }
  };
}

async function render() {
  if (path === '/login' || path === '/register') {
    const login = path === '/login';
    view.innerHTML = `<form><h1>${login?'Вход':'Регистрация'}</h1>
      <label>Логин<input name="login" required pattern="[a-zA-Z0-9_]{3,24}" title="3–24 символа: латиница, цифры, _" placeholder="Латиница, цифры, _"></label>
      <label>Пароль<input name="password" type="password" required minlength="8" maxlength="128" placeholder="От 8 символов"></label>
      <button>${login?'Войти':'Зарегистрироваться'}</button>
      <a href="${login?'/register':'/login'}">${login?'Создать аккаунт':'Уже есть аккаунт'}</a></form>`;
    return submitTo(path.slice(1),'POST',()=>'/');
  }
  nav.innerHTML = '<button class="plain">Выйти</button>';
  nav.querySelector('button').onclick = () => api('logout','POST').then(()=>location.href='/login').catch(showError);
  if (path === '/') {
    const {user,items} = await api('history');
    nav.insertAdjacentHTML('afterbegin',`<small>${esc(user.login)} · ${user.role==='admin'?'Администратор':'Пользователь'}</small>`);
    view.innerHTML = `<div class="heading"><h1>История запросов</h1><a class="btn" href="/new">+ Новый запрос</a></div>` +
      (items.map(r=>`<a class="row" href="/history/${r.id}"><div><strong>${esc(r.city)}</strong>
      <small>${esc(r.country)} · ${date(r)} · ${esc(r.login)}</small></div><b>${temp(r)}</b><span>→</span></a>`).join('') || '<p>Запросов пока нет. Добавьте первый город.</p>');
    return;
  }
  view.innerHTML = '<a href="/">← История запросов</a>';
  const row = id ? await api('history/'+id) : null;
  if (path === '/new' || path.endsWith('/edit')) {
    view.insertAdjacentHTML('beforeend',`<form><h1>${id?'Изменить запрос':'Новый запрос'}</h1>
      <label>Город<input required name="city" minlength="2" maxlength="80" pattern="[\\p{L} .’'\\-]+" title="Введите название города" value="${esc(row?.city || '')}" placeholder="Например, Казань"></label>
      ${id?'<small>При сохранении погода и время запроса обновятся.</small>':''}
      <button>${id?'Сохранить':'Узнать погоду'}</button></form>`);
    return submitTo(id?'history/'+id:'history',id?'PUT':'POST',r=>'/history/'+r.id);
  }
  view.insertAdjacentHTML('beforeend',`<article><small>${esc(row.country)} · ${date(row)} · ${esc(row.login)}</small>
    <h1>${esc(row.city)}</h1><div class="degrees">${temp(row)}</div>
    <div class="stats"><div>Влажность <strong>${row.humidity}%</strong></div><div>Ветер <strong>${row.wind} км/ч</strong></div></div></article>
    <div class="actions"><a class="btn" href="${path}/edit">Изменить</a><button class="plain">Удалить</button></div>`);
  view.querySelector('button').onclick = async () => {
    if (!confirm('Удалить запись?')) return;
    try { await api('history/'+id,'DELETE'); location.href='/'; } catch(err){ showError(err); }
  };
}
render().catch(showError);
