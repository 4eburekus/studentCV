import React, { createContext, useContext, useState, useCallback } from 'react';

const NotificationContext = createContext();

export const useNotifications = () => useContext(NotificationContext);

export const NotificationProvider = ({ children }) => {
  // Оставляем только тосты, историю убрали
  const [toasts, setToasts] = useState([]);

  const addNotification = useCallback((type, title, message) => {
    const toastId = Date.now();
    
    // Добавляем только в тосты
    setToasts(prev => [...prev, { type, title, message, toastId }]);

    // Автоудаление через 5 секунд
    setTimeout(() => {
      setToasts(prev => prev.filter(t => t.toastId !== toastId));
    }, 5000);
  }, []);

  const removeToast = (toastId) => {
    setToasts(prev => prev.filter(t => t.toastId !== toastId));
  };

  return (
    <NotificationContext.Provider value={{ toasts, addNotification, removeToast }}>
      {children}
    </NotificationContext.Provider>
  );
};