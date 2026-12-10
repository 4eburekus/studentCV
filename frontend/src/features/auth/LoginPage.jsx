import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';

export const LoginPage = () => {
  const navigate = useNavigate();
  const [login, setLogin] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');

  const handleLogin = (e) => {
    e.preventDefault();
    // Имитация запроса к API (в будущем заменим на POST /auth/login)
    if (login === 'teacher' && password === 'Teacher123!') {
      // Сохраняем токен и роль (как указано в инструкции по бэкенду)
      localStorage.setItem('token', 'mock-jwt-token-12345');
      localStorage.setItem('role', 'teacher');
      navigate('/journal'); // После входа ведем в журнал
    } else {
      setError('Неверный логин или пароль. (Подсказка: teacher / Teacher123!)');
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
          <button type="submit" className="w-full bg-blue-700 hover:bg-blue-800 text-white font-bold py-2.5 rounded-lg transition-colors shadow-sm mt-2">
            Войти
          </button>
        </form>
      </div>
    </div>
  );
};