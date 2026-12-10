import React, { StrictMode } from 'react'; // <--- ДОБАВИЛИ React В ИМПОРТ
import { createRoot } from 'react-dom/client';
import './index.css';
import App from './App.jsx';
import { NotificationProvider } from './context/NotificationContext.jsx';

createRoot(document.getElementById('root')).render(
  <React.StrictMode>
    <NotificationProvider>
      <App />
    </NotificationProvider>
  </React.StrictMode>
);