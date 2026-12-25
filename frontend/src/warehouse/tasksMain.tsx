import React from 'react';
import { createRoot } from 'react-dom/client';
import LabelSheet from './LabelSheet';
import TaskApp from './TaskApp';
import './tasks.css';

// ?labels=LP000001,LP000002 prints license plate labels instead of opening the task app
const labels = new URLSearchParams(window.location.search).get('labels');

createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    {labels ? <LabelSheet nos={labels} /> : <TaskApp />}
  </React.StrictMode>,
);
