import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { login as loginRequest } from '../../services/api';

export const LoginPage = () => {
  const navigate = useNavigate();
  const [login, setLogin] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  // Проверка на сервере: bcrypt по password_hash из таблицы teachers, в ответ -
  // подписанный JWT. Раньше здесь было сравнение login === 'teacher' &&
  // password === 'Teacher123!' - то есть пароль лежал в собранном бандле, и
  // «вход» обходился любым запросом с непустым заголовком.
  const handleLogin = async (e) => {
    e.preventDefault();
    setError('');
    setBusy(true);
    try {
      await loginRequest(login, password);
      navigate('/journal'); // после входа ведём в список журналов
    } catch (err) {
      // 401 приходит одинаковым текстом на «нет такого логина» и на «неверный
      // пароль» - сервер не должен говорить, какой из двух случаев.
      setError(typeof err.detail === 'string' ? err.detail : 'Не удалось войти');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="min-h-screen bg-slate-100 flex items-center justify-center p-4 font-sans">
      <div className="bg-white p-8 rounded-xl shadow-lg border border-blue-100 w-full max-w-md">
        <div className="text-center mb-8">
          <h1 className="text-2xl font-bold text-blue-900">StudentCV</h1>
          <p className="text-sm text-gray-500 mt-1">Вход в систему</p>
        </div>

        {error && <div className="bg-red-50 text-red-600 p-3 rounded-lg text-sm mb-4">{error}</div>}

        <form onSubmit={handleLogin} className="space-y-4">
          <div>
            <label className="block text-sm font-semibold text-gray-700 mb-1">Логин</label>
            <input 
              type="text" 
              value={login} 
              onChange={(e) => setLogin(e.target.value)} 
              className="w-full border border-gray-300 rounded-lg px-4 py-2 focus:ring-2 focus:ring-blue-500 outline-none" 
              placeholder="teacher"
              required 
            />
          </div>
          <div>
            <label className="block text-sm font-semibold text-gray-700 mb-1">Пароль</label>
            <input 
              type="password" 
              value={password} 
              onChange={(e) => setPassword(e.target.value)} 
              className="w-full border border-gray-300 rounded-lg px-4 py-2 focus:ring-2 focus:ring-blue-500 outline-none" 
              placeholder="••••••••"
              required 
            />
          </div>
          <button type="submit" disabled={busy}
            className="w-full bg-blue-700 hover:bg-blue-800 text-white font-bold py-2.5 rounded-lg transition-colors shadow-sm mt-2 disabled:opacity-50">
            {busy ? 'Проверка…' : 'Войти'}
          </button>
        </form>
      </div>
    </div>
  );
};