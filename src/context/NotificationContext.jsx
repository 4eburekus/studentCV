import React, { createContext, useContext, useState, useCallback } from 'react';

const NotificationContext = createContext();

export const useNotifications = () => useContext(NotificationContext);

export const NotificationProvider = ({ children }) => {
  const [notifications, setNotifications] = useState([
    // Начальные моки для истории
    { id: 1, type: 'success', title: 'Студент отмечен', message: 'Иванов И.И. успешно распознан.', isRead: false, time: new Date(Date.now() - 5000) },
    { id: 2, type: 'error', title: 'Камера недоступна', message: 'Потеря связи с камерой в аудитории А-301.', isRead: false, time: new Date(Date.now() - 60000) },
    { id: 3, type: 'warning', title: 'Низкая точность', message: 'Совпадение менее 70% для студента Петрова П.П.', isRead: true, time: new Date(Date.now() - 3600000) },
  ]);
  const [toasts, setToasts] = useState([]);

  // Добавление уведомления (и в историю, и в тост)
  const addNotification = useCallback((type, title, message) => {
    const newNotif = {
      id: Date.now(),
      type,
      title,
      message,
      isRead: false,
      time: new Date()
    };

    // Добавляем в историю
    setNotifications(prev => [newNotif, ...prev]);

    // Показываем тост
    const toastId = Date.now();
    setToasts(prev => [...prev, { ...newNotif, toastId }]);

    // Автоудаление тоста через 5 секунд
    setTimeout(() => {
      setToasts(prev => prev.filter(t => t.toastId !== toastId));
    }, 5000);
  }, []);

  const markAsRead = (id) => {
    setNotifications(prev => prev.map(n => n.id === id ? { ...n, isRead: true } : n));
  };

  const markAllAsRead = () => {
    setNotifications(prev => prev.map(n => ({ ...n, isRead: true })));
  };

  const removeToast = (toastId) => {
    setToasts(prev => prev.filter(t => t.toastId !== toastId));
  };

  return (
    <NotificationContext.Provider value={{ notifications, toasts, addNotification, markAsRead, markAllAsRead, removeToast }}>
      {children}
    </NotificationContext.Provider>
  );
};