import React from 'react';
import { BrowserRouter, Routes, Route, Navigate, Link, Outlet } from 'react-router-dom';

// ... ваши старые импорты ...
import { SchedulePage } from './features/schedule/SchedulePage';
import { LessonJournalPage } from './features/attendance/LessonJournalPage';
// import { StudentsPage } from './features/students/StudentsPage'; // УБРАЛИ

import { AdminLayout } from './features/admin/AdminLayout';
import { TeachersPage } from './features/admin/TeachersPage';
import { LessonsPage } from './features/admin/LessonsPage';
import { DisciplinesPage } from './features/admin/DisciplinesPage';
import { AdminStudentsPage } from './features/admin/AdminStudentsPage';
import { AdminSchedulePage } from './features/admin/AdminSchedulePage';
import { RecognitionWindow } from './features/recognition/RecognitionWindow';
import { LoginPage } from './features/auth/LoginPage';

// Новые страницы для препода
import { DisciplinesListPage } from './features/journal/DisciplinesListPage';
import { TeacherJournalPage } from './features/journal/TeacherJournalPage';

import { ToastContainer } from './components/ui/ToastContainer';
import './App.css';

const ProtectedRoute = () => {
  const token = localStorage.getItem('token');
  return token ? <Outlet /> : <Navigate to="/login" replace />;
};

const Nav = () => (
  <nav className="bg-blue-900 text-white px-6 py-3 flex justify-between items-center">
    <div className="flex gap-6">
      <Link to="/journal" className="hover:underline font-semibold">Мои журналы</Link>
      <Link to="/schedule" className="hover:underline">Расписание</Link>
      <Link to="/recognition" className="hover:underline">Распознавание</Link>
      <Link to="/admin/teachers" className="hover:underline">Админка</Link>
    </div>
  </nav>
);

export default function App() {
  return (
    <BrowserRouter>
      <Nav />
      <Routes>
        <Route path="/login" element={<LoginPage />} />

        <Route element={<ProtectedRoute />}>
          <Route path="/" element={<Navigate to="/journal" replace />} />
          
          {/* Список дисциплин препода */}
          <Route path="/journal" element={<DisciplinesListPage />} />
          
          {/* Журнал конкретной дисциплины (динамический ID) */}
          <Route path="/journal/:disciplineId" element={<TeacherJournalPage />} />
          
          <Route path="/schedule" element={<SchedulePage />} />
          <Route path="/lessons/:lessonId" element={<LessonJournalPage />} />
          <Route path="/recognition" element={<RecognitionWindow />} />
          {/* <Route path="/students" element={<StudentsPage />} /> УБРАЛИ */}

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