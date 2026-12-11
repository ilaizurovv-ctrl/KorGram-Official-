(() => {
  const tg = window.Telegram?.WebApp;
  const account = document.getElementById("account");
  const status = document.getElementById("status");
  const inventory = document.getElementById("inventory");
  const apiBase = window.KORGRAM_API_BASE || "";

  if (!tg || !tg.initData) {
    account.textContent = "Открой Mini App через Telegram";
    status.textContent = "Для входа нужны подписанные Telegram initData.";
    inventory.textContent = "Данные инвентаря доступны после авторизации.";
    return;
  }

  tg.ready();
  tg.expand();
  const headers = { "X-Telegram-Init-Data": tg.initData };

  async function load() {
    try {
      const [meResponse, inventoryResponse, statusResponse] = await Promise.all([
        fetch(apiBase + "/api/me", { headers }),
        fetch(apiBase + "/api/inventory", { headers }),
        fetch(apiBase + "/api/upgrade/status")
      ]);
      if (!meResponse.ok) throw new Error("Не удалось подтвердить Telegram-профиль.");
      const me = await meResponse.json();
      account.textContent = me.first_name ? me.first_name + (me.username ? " · @" + me.username : "") : "Telegram ID " + me.id;
      status.textContent = "Авторизация подтверждена сервером.";
      if (inventoryResponse.ok) {
        const data = await inventoryResponse.json();
        inventory.textContent = data.items.length
          ? data.items.map(item => item.name + " · " + item.rarity).join("\n")
          : "Пока нет NFT в инвентаре.";
        inventory.style.whiteSpace = "pre-line";
      } else {
        inventory.textContent = "Инвентарь временно недоступен.";
      }
      if (statusResponse.ok) {
        const game = await statusResponse.json();
        document.getElementById("upgrade").textContent = game.enabled ? "Открыть Upgrade" : "Скоро будет доступно";
      }
    } catch (error) {
      account.textContent = "Ошибка подключения";
      status.textContent = error.message || "Проверь адрес API и настройки сервера.";
      inventory.textContent = "Не удалось загрузить инвентарь.";
    }
  }
  load();
})();
