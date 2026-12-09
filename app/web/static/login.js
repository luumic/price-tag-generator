"use strict";

const form = document.getElementById("login-form");
const errorBox = document.getElementById("login-error");

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  errorBox.hidden = true;
  const button = form.querySelector("button");
  button.disabled = true;
  try {
    const response = await fetch("/api/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username: form.username.value, password: form.password.value }),
    });
    if (response.ok) {
      window.location.replace("/editor");
      return;
    }
    errorBox.textContent = response.status === 401
      ? "Неверный логин или пароль."
      : `Не удалось войти (ошибка ${response.status}).`;
  } catch {
    errorBox.textContent = "Сервер недоступен. Проверьте подключение и попробуйте снова.";
  }
  errorBox.hidden = false;
  button.disabled = false;
});
