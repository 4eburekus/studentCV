// src/App.jsx
import React from 'react';
import { BrowserRouter, Routes, Route, Navigate, Link, Outlet } from 'react-router-dom';

// Ваши старые страницы
import { SchedulePage } from './features/schedule/SchedulePage';
import { LessonJournalPage } from './features/attendance/LessonJournalPage';
import { StudentsPage } from './features/students/StudentsPage';

// Новые страницы админки
import { AdminLayout } from './features/admin/AdminLayout';
import { TeachersPage } from './features/admin/TeachersPage';
import { LessonsPage } from './features/admin/LessonsPage';
import { DisciplinesPage } from './features/admin/DisciplinesPage';
import { AdminStudentsPage } from './features/admin/AdminStudentsPage';
import { AdminSchedulePage } from './features/admin/AdminSchedulePage';

// Окно распознавания лиц
import { RecognitionWindow } from './features/recognition/RecognitionWindow';

// Авторизация и Журнал преподавателя
import { LoginPage } from './features/auth/LoginPage';
import { TeacherJournalPage } from './features/journal/TeacherJournalPage';

import { ToastContainer } from './components/ui/ToastContainer';

import './App.css';

// Компонент защиты маршрутов
const ProtectedRoute = () => {
  const token = localStorage.getItem('token');
  // Если токена нет — редирект на логин
  return token ? <Outlet /> : <Navigate to="/login" replace />;
};

const Nav = () => (
  <nav className="bg-blue-900 text-white px-6 py-3 flex justify-between items-center">
    <div className="flex gap-6">
      <Link to="/journal" className="hover:underline font-semibold">Журнал</Link>
      <Link to="/schedule" className="hover:underline">Расписание</Link>
      <Link to="/students" className="hover:underline">Студенты</Link>
      <Link to="/recognition" className="hover:underline">Распознавание</Link>
      <Link to="/admin/teachers" className="hover:underline">Админка</Link>
    </div>
  </nav>
);

export default function App() {
  return (
    <BrowserRouter>
      {/* Навигацию можно скрыть на странице логина, но для простоты оставим везде */}
      <Nav />
      <Routes>
        {/* Открытый маршрут только для логина */}
        <Route path="/login" element={<LoginPage />} />

        {/* Все остальные маршруты защищены (требуют токен) */}
        <Route element={<ProtectedRoute />}>
          {/* Корневой путь ведет на журнал преподавателя */}
          <Route path="/" element={<Navigate to="/journal" replace />} />
          
          {/* Новый журнал преподавателя */}
          <Route path="/journal" element={<TeacherJournalPage />} />
          
          {/* Ваши обычные страницы */}
          <Route path="/schedule" element={<SchedulePage />} />
          <Route path="/lessons/:lessonId" element={<LessonJournalPage />} />
          <Route path="/students" element={<StudentsPage />} />
          <Route path="/recognition" element={<RecognitionWindow />} />

          {/* Админ-панель с общим Layout (Sidebar) */}
          <Route path="/admin" element={<AdminLayout />}>
            <Route index element={<Navigate to="schedule" replace />} />
            <Route path="teachers" element={<TeachersPage />} />
            <Route path="lessons" element={<LessonsPage />} />
            <Route path="schedule" element={<AdminSchedulePage />} />
            <Route path="disciplines" element={<DisciplinesPage />} />
            <Route path="students" element={<AdminStudentsPage />} />
          </Route>
        </Route>
      </Routes>
      <ToastContainer />
    </BrowserRouter>
  );
}