/* Only authored UI labels are translated. Device names, URLs, uploaded text
 * and protocol values never go through the phrase matcher. */
(() => {
  "use strict";
  const i = window.BasswiesnI18n;
  // Both LAB return paths require standby and a hard limit. An ordinary
  // replay is different: the listener can turn on the radio beforehand.
  const stationSafety = {
    de: {
      standby: "Rückkehr gesperrt: Beim Aufwachen kann das Radio das Lautstärkelimit überschreiten.",
      alternative: "Radio selbst einschalten, Lautstärke prüfen und den Sender unter „Zuletzt gehört“ oder „Sender“ auswählen.",
      blocked: "Kein Startversuch. Das Lautstärkelimit ist beim Aufwachen nicht sicher.",
      exceeded: "Lautstärkelimit bei ausgeschalteter Stummschaltung überschritten. Wiedergabe nicht bestätigt. Lautstärke, Stummschaltung und Quelle am Radio prüfen. Kein automatischer Neuversuch.",
    },
    en: {
      standby: "Return disabled: the radio may exceed the volume limit when waking up.",
      alternative: "Turn on the radio yourself, check the volume and select the station under Recently listened or Stations.",
      blocked: "No start attempted. The volume limit cannot be guaranteed when waking up.",
      exceeded: "Volume limit exceeded while unmuted. Playback not confirmed. Check volume, mute and source on the radio. No automatic retry.",
    },
    fr: {
      standby: "Retour désactivé : la radio peut dépasser la limite de volume en sortant de veille.",
      alternative: "Allumez la radio, vérifiez le volume et choisissez la station dans les écoutes récentes ou la liste des stations.",
      blocked: "Aucune tentative de lecture. La limite de volume ne peut pas être garantie à la sortie de veille.",
      exceeded: "Limite de volume dépassée avec le son activé. Lecture non confirmée. Vérifiez le volume, le mode muet et la source sur la radio. Aucun nouvel essai automatique.",
    },
    es: {
      standby: "Retorno desactivado: la radio puede superar el límite de volumen al salir del modo de espera.",
      alternative: "Enciende la radio, comprueba el volumen y elige una emisora en el historial o en la lista de emisoras.",
      blocked: "No se intentó iniciar la reproducción. El límite de volumen no está garantizado al salir del modo de espera.",
      exceeded: "Se superó el límite de volumen con el sonido activado. Reproducción sin confirmar. Comprueba el volumen, el silencio y la fuente en la radio. Sin reintento automático.",
    },
    it: {
      standby: "Ritorno disattivato: la radio può superare il limite di volume uscendo dallo standby.",
      alternative: "Accendi la radio, controlla il volume e scegli la stazione dagli ascolti recenti o dall’elenco delle stazioni.",
      blocked: "Nessun tentativo di avvio. Il limite di volume non è garantito all’uscita dallo standby.",
      exceeded: "Limite di volume superato con audio attivo. Riproduzione non confermata. Verifica volume, silenzioso e sorgente sulla radio. Nessun nuovo tentativo automatico.",
    },
    nl: {
      standby: "Terugkeren uitgeschakeld: bij het inschakelen kan de radio de volumelimiet overschrijden.",
      alternative: "Zet de radio zelf aan, controleer het volume en kies de zender uit de luistergeschiedenis of de zenderlijst.",
      blocked: "Geen startpoging. Bij het inschakelen is de volumelimiet niet gegarandeerd.",
      exceeded: "Volumelimiet overschreden met geluid aan. Afspelen niet bevestigd. Controleer volume, demping en bron op de radio. Geen automatische nieuwe poging.",
    },
    pt: {
      standby: "Regresso bloqueado: ao sair do modo de espera, o rádio pode ultrapassar o limite de volume.",
      alternative: "Ligue o rádio, verifique o volume e escolha a estação no histórico de escuta ou na lista de estações.",
      blocked: "Não se tentou iniciar a reprodução. Não é possível garantir o limite de volume ao ligar.",
      exceeded: "Limite de volume ultrapassado com som ativo. Reprodução não confirmada. Verifique o volume, o modo silencioso e a fonte no rádio. Sem nova tentativa automática.",
    },
    da: {
      standby: "Tilbagevenden blokeret: Radioen kan overskride lydstyrkegrænsen, når den vågner.",
      alternative: "Tænd selv radioen, kontrollér lydstyrken, og vælg stationen i lyttehistorikken eller stationslisten.",
      blocked: "Intet startforsøg. Grænsen for lydstyrke kan ikke garanteres ved opvågning.",
      exceeded: "Lydstyrkegrænsen blev overskredet med lyden slået til. Afspilning ikke bekræftet. Kontrollér lydstyrke, lydløs tilstand og kilde på radioen. Intet automatisk nyt forsøg.",
    },
    sv: {
      standby: "Återgång spärrad: Radion kan överskrida volymgränsen när den vaknar.",
      alternative: "Slå på radion själv, kontrollera volymen och välj stationen i lyssningshistoriken eller stationslistan.",
      blocked: "Inget startförsök. Volymgränsen kan inte garanteras när radion vaknar.",
      exceeded: "Volymgränsen överskreds med ljudet på. Uppspelningen är inte bekräftad. Kontrollera volym, ljud av och källa på radion. Inget automatiskt nytt försök.",
    },
    no: {
      standby: "Retur sperret: Radioen kan overskride volumgrensen når den våkner.",
      alternative: "Slå på radioen selv, sjekk volumet og velg stasjonen fra lyttehistorikken eller stasjonslisten.",
      blocked: "Ingen startforsøk. Volumgrensen kan ikke garanteres når radioen våkner.",
      exceeded: "Volumgrensen ble overskredet med lyden på. Avspilling ikke bekreftet. Sjekk volum, demping og kilde på radioen. Ingen automatiske nye forsøk.",
    },
    fi: {
      standby: "Paluu estetty: radio voi ylittää äänenvoimakkuusrajan herätessään.",
      alternative: "Kytke radio itse päälle, tarkista äänenvoimakkuus ja valitse asema kuunteluhistoriasta tai asemaluettelosta.",
      blocked: "Käynnistystä ei yritetty. Äänenvoimakkuusrajaa ei voida taata herätessä.",
      exceeded: "Äänenvoimakkuusraja ylittyi äänen ollessa päällä. Toistoa ei vahvistettu. Tarkista radion äänenvoimakkuus, mykistys ja lähde. Ei automaattista uutta yritystä.",
    },
    pl: {
      standby: "Powrót zablokowany: przy wybudzaniu radio może przekroczyć limit głośności.",
      alternative: "Włącz radio, sprawdź głośność i wybierz stację z historii słuchania lub listy stacji.",
      blocked: "Nie podjęto próby uruchomienia. Przy wybudzaniu nie można zagwarantować limitu głośności.",
      exceeded: "Przekroczono limit głośności przy włączonym dźwięku. Nie potwierdzono odtwarzania. Sprawdź głośność, wyciszenie i źródło w radiu. Bez automatycznego ponawiania.",
    },
    cs: {
      standby: "Návrat je zablokován: při probuzení může rádio překročit limit hlasitosti.",
      alternative: "Zapněte rádio, zkontrolujte hlasitost a vyberte stanici z historie poslechu nebo ze seznamu stanic.",
      blocked: "Bez pokusu o spuštění. Při probuzení nelze zaručit limit hlasitosti.",
      exceeded: "Při zapnutém zvuku byl překročen limit hlasitosti. Přehrávání nepotvrzeno. Zkontrolujte hlasitost, ztlumení a zdroj na rádiu. Bez automatického opakování.",
    },
    sk: {
      standby: "Návrat je zablokovaný: pri prebudení môže rádio prekročiť limit hlasitosti.",
      alternative: "Zapnite rádio, skontrolujte hlasitosť a vyberte stanicu z histórie počúvania alebo zo zoznamu staníc.",
      blocked: "Bez pokusu o spustenie. Pri prebudení nie je možné zaručiť limit hlasitosti.",
      exceeded: "Pri zapnutom zvuku bol prekročený limit hlasitosti. Prehrávanie nepotvrdené. Skontrolujte hlasitosť, stíšenie a zdroj na rádiu. Bez automatického opakovania.",
    },
    hu: {
      standby: "Visszatérés letiltva: ébredéskor a rádió túllépheti a hangerőkorlátot.",
      alternative: "Kapcsolja be a rádiót, ellenőrizze a hangerőt, majd válasszon állomást az előzményekből vagy az állomáslistából.",
      blocked: "Nem történt indítási kísérlet. Ébredéskor a hangerőkorlát nem garantálható.",
      exceeded: "Bekapcsolt hang mellett a hangerő túllépte a korlátot. A lejátszás nincs megerősítve. Ellenőrizze a rádión a hangerőt, a némítást és a forrást. Nincs automatikus újrapróbálkozás.",
    },
    ro: {
      standby: "Revenire blocată: la ieșirea din standby, radioul poate depăși limita de volum.",
      alternative: "Porniți radioul, verificați volumul și alegeți postul din istoricul de ascultare sau din lista de posturi.",
      blocked: "Nu s-a încercat pornirea. Limita de volum nu poate fi garantată la ieșirea din standby.",
      exceeded: "Limita de volum a fost depășită cu sunetul activat. Redare neconfirmată. Verificați volumul, modul silențios și sursa la radio. Fără reîncercare automată.",
    },
    bg: {
      standby: "Връщането е блокирано: при събуждане радиото може да надвиши ограничението на звука.",
      alternative: "Включете радиото, проверете силата на звука и изберете станция от историята или списъка със станции.",
      blocked: "Не е правен опит за старт. Ограничението на звука не може да се гарантира при събуждане.",
      exceeded: "Ограничението е надвишено при включен звук. Възпроизвеждането не е потвърдено. Проверете силата на звука, заглушаването и източника на радиото. Без автоматичен повторен опит.",
    },
    hr: {
      standby: "Povratak blokiran: pri buđenju radio može prekoračiti ograničenje glasnoće.",
      alternative: "Uključite radio, provjerite glasnoću i odaberite postaju iz povijesti slušanja ili s popisa postaja.",
      blocked: "Pokretanje nije pokušano. Ograničenje glasnoće nije zajamčeno pri buđenju.",
      exceeded: "Prekoračeno je ograničenje glasnoće uz uključen zvuk. Reprodukcija nije potvrđena. Provjerite glasnoću, utišavanje i izvor na radiju. Nema automatskog ponavljanja.",
    },
    sl: {
      standby: "Vrnitev je blokirana: ob prebujanju lahko radio preseže omejitev glasnosti.",
      alternative: "Vklopite radio, preverite glasnost in izberite postajo iz zgodovine poslušanja ali seznama postaj.",
      blocked: "Brez poskusa zagona. Ob prebujanju ni mogoče zagotoviti omejitve glasnosti.",
      exceeded: "Omejitev glasnosti je bila presežena ob vklopljenem zvoku. Predvajanje ni potrjeno. Preverite glasnost, utišanje in vir na radiu. Brez samodejnega ponovnega poskusa.",
    },
    el: {
      standby: "Η επιστροφή αποκλείστηκε: κατά την αφύπνιση το ραδιόφωνο μπορεί να υπερβεί το όριο έντασης.",
      alternative: "Ενεργοποιήστε το ραδιόφωνο, ελέγξτε την ένταση και επιλέξτε σταθμό από το ιστορικό ακρόασης ή τη λίστα σταθμών.",
      blocked: "Δεν έγινε προσπάθεια έναρξης. Το όριο έντασης δεν είναι εγγυημένο κατά την αφύπνιση.",
      exceeded: "Υπέρβαση ορίου έντασης με τον ήχο ενεργό. Η αναπαραγωγή δεν επιβεβαιώθηκε. Ελέγξτε ένταση, σίγαση και πηγή στο ραδιόφωνο. Χωρίς αυτόματη επανάληψη.",
    },
    tr: {
      standby: "Geri dönüş engellendi: Radyo uyanırken ses sınırını aşabilir.",
      alternative: "Radyoyu kendiniz açın, ses düzeyini kontrol edin ve dinleme geçmişinden veya istasyon listesinden bir istasyon seçin.",
      blocked: "Başlatma denenmedi. Uyanma sırasında ses sınırı garanti edilemez.",
      exceeded: "Ses açıkken sınır aşıldı. Çalma doğrulanmadı. Radyoda ses düzeyini, sessiz modunu ve kaynağı kontrol edin. Otomatik tekrar yok.",
    },
    ru: {
      standby: "Возврат заблокирован: при пробуждении радио может превысить предел громкости.",
      alternative: "Включите радио, проверьте громкость и выберите станцию из истории прослушивания или списка станций.",
      blocked: "Запуск не выполнялся. При пробуждении нельзя гарантировать ограничение громкости.",
      exceeded: "Предел громкости превышен при включённом звуке. Воспроизведение не подтверждено. Проверьте громкость, режим отключения звука и источник на радио. Автоматического повтора не будет.",
    },
    uk: {
      standby: "Повернення заблоковано: під час пробудження радіо може перевищити межу гучності.",
      alternative: "Увімкніть радіо, перевірте гучність і виберіть станцію з історії прослуховування або списку станцій.",
      blocked: "Спроби запуску не було. Під час пробудження неможливо гарантувати обмеження гучності.",
      exceeded: "Межу гучності перевищено при ввімкненому звуку. Відтворення не підтверджено. Перевірте гучність, режим вимкнення звуку та джерело на радіо. Без автоматичного повтору.",
    },
    ja: {
      standby: "復帰は無効です。待機状態から復帰するときに音量の上限を超える可能性があります。",
      alternative: "ラジオの電源を自分で入れ、音量を確認してから、再生履歴または放送局一覧で局を選んでください。",
      blocked: "再生を開始していません。復帰時には音量の上限を保証できません。",
      exceeded: "消音していない状態で音量の上限を超えました。再生は未確認です。ラジオの音量、消音設定、音源を確認してください。自動再試行はしません。",
    },
    zh: {
      standby: "已禁止恢复播放：收音机从待机状态唤醒时，音量可能超过上限。",
      alternative: "请自行打开收音机，检查音量，然后从收听历史或电台列表中选择电台。",
      blocked: "未尝试播放。唤醒时无法保证音量不超过上限。",
      exceeded: "非静音状态下音量已超过上限。播放未确认。请检查收音机的音量、静音设置和音源。不会自动重试。",
    },
    ko: {
      standby: "복귀가 차단되었습니다. 대기 모드에서 깨어날 때 음량이 상한을 초과할 수 있습니다.",
      alternative: "라디오를 직접 켜고 음량을 확인한 뒤 청취 기록이나 방송국 목록에서 방송국을 선택하세요.",
      blocked: "재생을 시도하지 않았습니다. 대기 모드에서 깨어날 때는 음량 제한을 보장할 수 없습니다.",
      exceeded: "음소거가 꺼진 상태에서 음량 상한을 초과했습니다. 재생이 확인되지 않았습니다. 라디오의 음량, 음소거 및 소스를 확인하세요. 자동으로 재시도하지 않습니다.",
    },
    th: {
      standby: "ปิดการกลับไปเล่นต่อไว้ เพราะเมื่อออกจากโหมดสแตนด์บาย ระดับเสียงวิทยุอาจเกินขีดจำกัด",
      alternative: "เปิดวิทยุเอง ตรวจสอบระดับเสียง แล้วเลือกสถานีจากประวัติการฟังหรือรายการสถานี",
      blocked: "ไม่ได้ลองเริ่มเล่น ไม่สามารถรับประกันขีดจำกัดเสียงเมื่อออกจากโหมดสแตนด์บาย",
      exceeded: "ระดับเสียงเกินขีดจำกัดขณะเปิดเสียง ยังไม่ยืนยันการเล่น ตรวจสอบระดับเสียง การปิดเสียง และแหล่งเสียงที่วิทยุ ระบบจะไม่ลองซ้ำอัตโนมัติ",
    },
    "zh-Hant": {
      standby: "已停用返回播放：收音機從待機狀態喚醒時，音量可能超出上限。",
      alternative: "請自行開啟收音機，檢查音量，再從收聽記錄或電台清單選擇電台。",
      blocked: "未嘗試播放。喚醒時無法保證音量不超出上限。",
      exceeded: "音量在未靜音時超出上限。播放尚未確認。請檢查收音機的音量、靜音設定和音源。不會自動重試。",
    },
  };
  i.stationSafety = language => stationSafety[i.normalizeLanguage(language)] || stationSafety.en;
  i.stationStartError = (language, error) => {
    const text = i.stationSafety(language);
    const detail = error?.payload?.detail;
    if (error?.status === 409 && detail?.code === "STATION_CEILING_WAKE_UNSAFE" && detail.status === "BLOCKED")
      return text.blocked + " " + text.alternative;
    if (error?.status === 502 && detail?.code === "STATION_CEILING_EXCEEDED" && detail.status === "DIVERGED")
      return "DIVERGED · " + text.exceeded;
    return "";
  };
  const powerLabels = {
    de: ["Energiesparen", "Ein", "Aus", "Automatischer Standby", "Vom Radio nicht gemeldet"],
    en: ["Power saving", "On", "Off", "Automatic standby", "Not reported by the radio"],
    fr: ["Économie d’énergie", "Activée", "Désactivée", "Mise en veille automatique", "Non indiqué par la radio"],
    es: ["Ahorro de energía", "Activado", "Desactivado", "Espera automática", "La radio no lo indica"],
    it: ["Risparmio energetico", "Attivo", "Disattivato", "Standby automatico", "Non indicato dalla radio"],
    pt: ["Poupança de energia", "Ativada", "Desativada", "Espera automática", "Não indicado pelo rádio"],
    nl: ["Energiebesparing", "Aan", "Uit", "Automatische stand-by", "Niet gemeld door de radio"],
    da: ["Strømbesparelse", "Til", "Fra", "Automatisk standby", "Ikke oplyst af radioen"],
    sv: ["Energisparläge", "På", "Av", "Automatiskt viloläge", "Uppgift saknas från radion"],
    no: ["Strømsparing", "På", "Av", "Automatisk hvilemodus", "Ikke oppgitt av radioen"],
    fi: ["Virransäästö", "Käytössä", "Pois käytöstä", "Automaattinen valmiustila", "Radio ei ilmoita tätä tietoa"],
    pl: ["Oszczędzanie energii", "Włączone", "Wyłączone", "Automatyczny tryb czuwania", "Radio nie podaje tej informacji"],
    cs: ["Úspora energie", "Zapnuto", "Vypnuto", "Automatický pohotovostní režim", "Rádio tento údaj neposkytuje"],
    sk: ["Úspora energie", "Zapnuté", "Vypnuté", "Automatický pohotovostný režim", "Rádio tento údaj neposkytuje"],
    hu: ["Energiatakarékosság", "Be", "Ki", "Automatikus készenlét", "A rádió nem közli ezt az adatot"],
    ro: ["Economisirea energiei", "Activată", "Dezactivată", "Standby automat", "Radioul nu comunică această informație"],
    bg: ["Пестене на енергия", "Включено", "Изключено", "Автоматичен режим на готовност", "Радиото не предоставя тази информация"],
    hr: ["Ušteda energije", "Uključeno", "Isključeno", "Automatsko stanje pripravnosti", "Radio ne šalje taj podatak"],
    sl: ["Varčevanje z energijo", "Vklopljeno", "Izklopljeno", "Samodejno stanje pripravljenosti", "Radio ne sporoča tega podatka"],
    el: ["Εξοικονόμηση ενέργειας", "Ενεργή", "Ανενεργή", "Αυτόματη αναμονή", "Δεν αναφέρεται από το ραδιόφωνο"],
    tr: ["Güç tasarrufu", "Açık", "Kapalı", "Otomatik bekleme", "Radyo bu bilgiyi bildirmiyor"],
    ru: ["Энергосбережение", "Вкл.", "Выкл.", "Автоматический переход в режим ожидания", "Радио не передаёт эти данные"],
    uk: ["Енергозбереження", "Увімкнено", "Вимкнено", "Автоматичний перехід у режим очікування", "Радіо не передає цих даних"],
    ja: ["省電力モード", "オン", "オフ", "自動スタンバイ", "ラジオから情報がありません"],
    zh: ["节能模式", "开启", "关闭", "自动待机", "收音机未提供此信息"],
    ko: ["절전 모드", "켜짐", "꺼짐", "자동 대기 모드", "라디오에서 정보를 제공하지 않음"],
    th: ["การประหยัดพลังงาน", "เปิด", "ปิด", "โหมดสแตนด์บายอัตโนมัติ", "วิทยุไม่ได้รายงานข้อมูลนี้"],
    "zh-Hant": ["節能模式", "開啟", "關閉", "自動待機", "收音機未提供此資訊"],
  };
  const powerKeys = ["radio_power_saving", "radio_power_on", "radio_power_off", "radio_standby_timer", "radio_not_reported"];
  i.keys.push(...powerKeys);
  for (const language of i.languages) {
    const labels = powerLabels[language] || powerLabels.en;
    powerKeys.forEach((key, index) => { i.catalogs[language][key] = labels[index]; });
  }
  // The range's initial value is a browser default, not a radio measurement.
  i.volumeHint = {
    de: "Aktualisiere den Radiostatus, um den Lautstärkeregler zu verwenden.",
    en: "Refresh the radio status to use the volume slider.",
    fr: "Actualisez l’état de la radio pour utiliser le curseur de volume.",
    es: "Actualiza el estado de la radio para usar el control de volumen.",
    it: "Aggiorna lo stato della radio per usare il cursore del volume.",
    pt: "Atualize o estado do rádio para usar o controlo deslizante do volume.",
    nl: "Vernieuw de radiostatus om de volumeschuif te gebruiken.",
    da: "Opdater radioens status for at bruge lydstyrkeskyderen.",
    sv: "Uppdatera radions status för att använda volymreglaget.",
    no: "Oppdater radioens status for å bruke volumkontrollen.",
    fi: "Päivitä radion tila, jotta voit käyttää äänenvoimakkuuden liukusäädintä.",
    pl: "Odśwież stan radia, aby użyć suwaka głośności.",
    cs: "Chcete-li použít posuvník hlasitosti, aktualizujte stav rádia.",
    sk: "Ak chcete použiť posuvník hlasitosti, obnovte stav rádia.",
    hu: "A hangerőcsúszka használatához frissítsd a rádió állapotát.",
    ro: "Actualizează starea radioului pentru a folosi glisorul de volum.",
    bg: "Обновете състоянието на радиото, за да използвате плъзгача за силата на звука.",
    hr: "Osvježite stanje radija za korištenje klizača glasnoće.",
    sl: "Za uporabo drsnika za glasnost osvežite stanje radia.",
    el: "Ανανεώστε την κατάσταση του ραδιοφώνου για να χρησιμοποιήσετε το ρυθμιστικό έντασης.",
    tr: "Ses kaydırıcısını kullanmak için radyo durumunu yenileyin.",
    ru: "Обновите состояние радио, чтобы использовать ползунок громкости.",
    uk: "Оновіть стан радіо, щоб скористатися повзунком гучності.",
    ja: "音量スライダーを使うには、ラジオの状態を更新してください。",
    zh: "请刷新收音机状态以使用音量滑块。",
    "zh-Hant": "請重新整理收音機狀態以使用音量滑桿。",
    ko: "음량 슬라이더를 사용하려면 라디오 상태를 새로 고치세요.",
    th: "รีเฟรชสถานะวิทยุเพื่อใช้แถบเลื่อนระดับเสียง",
  };
  const rows = {
    en: "Radio tools · LAB|Radio status and last source|Battery, amplifier and clock · XML|Wi-Fi, multiroom and latency · Logs|Announcements and doorbell · LAB|Mono and stereo · Compare|Load saved rooms|Check status on radio|Choose a room|Inspect XML|Analyze timeline|Clear inputs|Preview notification|Preview doorbell|Compare stereo and mono|Mute preview|Check draft|Play an MP3 announcement on a radio · LAB|Check MP3 and radio|Play once and return to station",
    de: "Radio-Werkzeuge · LAB|Radiostatus und letzte Quelle|Akku, Verstärker und Uhr · XML|WLAN, Multiroom und Latenz · Protokolle|Durchsagen und Klingel · LAB|Mono und Stereo · Hörvergleich|Gespeicherte Radios laden|Status am Radio prüfen|Bitte auswählen|XML auswerten|Zeitleiste auswerten|Eingaben löschen|Hinweiston anhören|Türklingel anhören|Stereo und Mono vergleichen|Vorschau stumm|Entwurf prüfen|Durchsage am Radio · MP3 · LAB|MP3 und Radio prüfen|Einmal abspielen und zurück zum Sender",
    fr: "Outils radio · LAB|État de la radio et dernière source|Batterie, amplificateur et horloge · XML|Wi-Fi, multiroom et latence · Journaux|Annonces et sonnette · LAB|Mono et stéréo · Comparaison|Charger les radios enregistrées|Vérifier l’état sur la radio|Choisir une pièce|Vérifier le XML|Analyser la chronologie|Effacer les saisies|Écouter la notification|Écouter la sonnette|Comparer stéréo et mono|Couper le son de l’aperçu|Vérifier le brouillon|Annonce MP3 sur la radio · LAB|Vérifier le MP3 et la radio|Lire une fois et revenir à la station",
    es: "Herramientas de radio · LAB|Estado de la radio y última fuente|Batería, amplificador y reloj · XML|Wi-Fi, multiroom y latencia · Registros|Avisos y timbre · LAB|Mono y estéreo · Comparación|Cargar radios guardadas|Consultar el estado de la radio|Elegir una habitación|Revisar XML|Analizar la cronología|Borrar entradas|Escuchar aviso|Escuchar timbre|Comparar estéreo y mono|Silenciar la vista previa|Revisar borrador|Aviso MP3 en la radio · LAB|Comprobar MP3 y radio|Reproducir una vez y volver a la emisora",
    it: "Strumenti radio · LAB|Stato della radio e ultima sorgente|Batteria, amplificatore e orologio · XML|Wi-Fi, multiroom e latenza · Registri|Annunci e campanello · LAB|Mono e stereo · Confronto|Carica le radio salvate|Verifica lo stato sulla radio|Scegli una stanza|Verifica XML|Analizza la cronologia|Cancella i dati inseriti|Ascolta la notifica|Ascolta il campanello|Confronta stereo e mono|Silenzia l’anteprima|Verifica la bozza|Annuncio MP3 sulla radio · LAB|Verifica MP3 e radio|Riproduci una volta e torna alla stazione",
    pt: "Ferramentas de rádio · LAB|Estado do rádio e última fonte|Bateria, amplificador e relógio · XML|Wi-Fi, multiroom e latência · Registos|Avisos e campainha · LAB|Mono e estéreo · Comparação|Carregar rádios guardados|Verificar estado no rádio|Escolher uma divisão|Verificar XML|Analisar cronologia|Limpar entradas|Ouvir aviso|Ouvir campainha|Comparar estéreo e mono|Silenciar pré-visualização|Verificar rascunho|Aviso MP3 no rádio · LAB|Verificar MP3 e rádio|Reproduzir uma vez e voltar à estação",
    nl: "Radiohulpmiddelen · LAB|Radiostatus en laatste bron|Accu, versterker en klok · XML|Wifi, multiroom en vertraging · Logboeken|Omroep en deurbel · LAB|Mono en stereo · Vergelijking|Opgeslagen radio’s laden|Status op de radio controleren|Kies een kamer|XML controleren|Tijdlijn analyseren|Invoer wissen|Melding beluisteren|Deurbel beluisteren|Stereo en mono vergelijken|Voorbeeld dempen|Concept controleren|MP3-bericht op de radio · LAB|MP3 en radio controleren|Eenmaal afspelen en terug naar de zender",
    da: "Radioværktøjer · LAB|Radiostatus og seneste kilde|Batteri, forstærker og ur · XML|Wi-Fi, multiroom og forsinkelse · Logfiler|Beskeder og dørklokke · LAB|Mono og stereo · Sammenligning|Indlæs gemte radioer|Tjek status på radioen|Vælg et rum|Tjek XML|Analysér tidslinjen|Ryd felterne|Afspil notifikationslyd|Afspil dørklokke|Sammenlign stereo og mono|Slå lyden fra i eksemplet|Tjek kladde|MP3-besked på radioen · LAB|Tjek MP3 og radio|Afspil én gang, og vend tilbage til stationen",
    sv: "Radioverktyg · LAB|Radiostatus och senaste källa|Batteri, förstärkare och klocka · XML|Wifi, multiroom och fördröjning · Loggar|Meddelanden och dörrklocka · LAB|Mono och stereo · Jämförelse|Läs in sparade radioapparater|Kontrollera status på radion|Välj ett rum|Kontrollera XML|Analysera tidslinjen|Rensa fälten|Lyssna på avisering|Lyssna på dörrklockan|Jämför stereo och mono|Tysta förhandslyssningen|Kontrollera utkastet|MP3-meddelande på radion · LAB|Kontrollera MP3 och radio|Spela en gång och återgå till stationen",
    no: "Radioverktøy · LAB|Radiostatus og siste kilde|Batteri, forsterker og klokke · XML|Wi-Fi, multirom og forsinkelse · Logger|Meldinger og ringeklokke · LAB|Mono og stereo · Sammenligning|Last inn lagrede radioer|Sjekk status på radioen|Velg rom|Sjekk XML|Analyser tidslinjen|Tøm feltene|Spill av varsellyd|Spill av ringeklokke|Sammenlign stereo og mono|Demp forhåndslytting|Sjekk utkast|MP3-melding på radioen · LAB|Sjekk MP3 og radio|Spill av én gang og gå tilbake til stasjonen",
    fi: "Radiotyökalut · LAB|Radion tila ja viimeisin lähde|Akku, vahvistin ja kello · XML|Wi-Fi, monihuone ja viive · Lokit|Kuulutukset ja ovikello · LAB|Mono ja stereo · Vertailu|Lataa tallennetut radiot|Tarkista tila radiosta|Valitse huone|Tarkista XML|Analysoi aikajana|Tyhjennä kentät|Kuuntele ilmoitusääni|Kuuntele ovikello|Vertaa stereo- ja monoääntä|Mykistä esikuuntelu|Tarkista luonnos|MP3-kuulutus radiossa · LAB|Tarkista MP3 ja radio|Toista kerran ja palaa kanavalle",
    pl: "Narzędzia radia · LAB|Stan radia i ostatnie źródło|Akumulator, wzmacniacz i zegar · XML|Wi-Fi, multiroom i opóźnienie · Dzienniki|Komunikaty i dzwonek · LAB|Mono i stereo · Porównanie|Wczytaj zapisane radia|Sprawdź stan na radiu|Wybierz pomieszczenie|Sprawdź XML|Analizuj oś czasu|Wyczyść pola|Odsłuchaj powiadomienie|Odsłuchaj dzwonek|Porównaj stereo i mono|Wycisz podgląd|Sprawdź wersję roboczą|Komunikat MP3 w radiu · LAB|Sprawdź MP3 i radio|Odtwórz raz i wróć do stacji",
    cs: "Nástroje rádia · LAB|Stav rádia a poslední zdroj|Baterie, zesilovač a hodiny · XML|Wi-Fi, multiroom a zpoždění · Protokoly|Hlášení a zvonek · LAB|Mono a stereo · Porovnání|Načíst uložená rádia|Zkontrolovat stav rádia|Vybrat místnost|Zkontrolovat XML|Analyzovat časovou osu|Vymazat vstupy|Přehrát upozornění|Přehrát zvonek|Porovnat stereo a mono|Ztlumit náhled|Zkontrolovat návrh|Hlášení MP3 v rádiu · LAB|Ověřit MP3 a rádio|Přehrát jednou a vrátit se ke stanici",
    sk: "Nástroje rádia · LAB|Stav rádia a posledný zdroj|Batéria, zosilňovač a hodiny · XML|Wi-Fi, multiroom a oneskorenie · Protokoly|Hlásenia a zvonček · LAB|Mono a stereo · Porovnanie|Načítať uložené rádiá|Skontrolovať stav rádia|Vybrať miestnosť|Skontrolovať XML|Analyzovať časovú os|Vymazať vstupy|Prehrať upozornenie|Prehrať zvonček|Porovnať stereo a mono|Stlmiť ukážku|Skontrolovať návrh|Hlásenie MP3 v rádiu · LAB|Overiť MP3 a rádio|Prehrať raz a vrátiť sa k stanici",
    hu: "Rádióeszközök · LAB|A rádió állapota és az utolsó forrás|Akkumulátor, erősítő és óra · XML|Wi-Fi, többszobás lejátszás és késés · Naplók|Bemondások és ajtócsengő · LAB|Monó és sztereó · Összehasonlítás|Mentett rádiók betöltése|A rádió állapotának ellenőrzése|Szoba kiválasztása|XML ellenőrzése|Idővonal elemzése|Mezők törlése|Értesítési hang meghallgatása|Csengő meghallgatása|Sztereó és monó összevetése|Előnézet némítása|Piszkozat ellenőrzése|MP3-bemondás a rádión · LAB|MP3 és rádió ellenőrzése|Lejátszás egyszer és visszatérés az adóhoz",
    ro: "Instrumente radio · LAB|Starea radioului și ultima sursă|Baterie, amplificator și ceas · XML|Wi-Fi, multiroom și latență · Jurnale|Anunțuri și sonerie · LAB|Mono și stereo · Comparație|Încarcă radiourile salvate|Verifică starea pe radio|Alege o cameră|Verifică XML|Analizează cronologia|Șterge datele introduse|Ascultă notificarea|Ascultă soneria|Compară stereo și mono|Dezactivează sunetul previzualizării|Verifică schița|Anunț MP3 la radio · LAB|Verifică fișierul MP3 și radioul|Redă o dată și revino la post",
    bg: "Инструменти за радиото · LAB|Състояние на радиото и последен източник|Батерия, усилвател и часовник · XML|Wi-Fi, мултирум и забавяне · Дневници|Съобщения и звънец · LAB|Моно и стерео · Сравнение|Зареди запазените радиа|Провери състоянието на радиото|Избери стая|Провери XML|Анализирай хронологията|Изчисти полетата|Чуй известието|Чуй звънеца|Сравни стерео и моно|Заглуши прегледа|Провери черновата|MP3 съобщение по радиото · LAB|Проверка на MP3 и радиото|Пусни веднъж и се върни към станцията",
    hr: "Alati za radio · LAB|Stanje radija i posljednji izvor|Baterija, pojačalo i sat · XML|Wi-Fi, više prostorija i kašnjenje · Zapisnici|Obavijesti i zvono · LAB|Mono i stereo · Usporedba|Učitaj spremljene radije|Provjeri stanje na radiju|Odaberi prostoriju|Provjeri XML|Analiziraj vremensku crtu|Očisti unos|Poslušaj obavijest|Poslušaj zvono|Usporedi stereo i mono|Utišaj pregled|Provjeri nacrt|MP3 obavijest na radiju · LAB|Provjeri MP3 i radio|Reproduciraj jednom i vrati se na postaju",
    sl: "Radijska orodja · LAB|Stanje radia in zadnji vir|Baterija, ojačevalnik in ura · XML|Wi-Fi, več prostorov in zakasnitev · Dnevniki|Obvestila in zvonec · LAB|Mono in stereo · Primerjava|Naloži shranjene radie|Preveri stanje na radiu|Izberi prostor|Preveri XML|Analiziraj časovnico|Počisti vnos|Poslušaj obvestilo|Poslušaj zvonec|Primerjaj stereo in mono|Utišaj predogled|Preveri osnutek|Obvestilo MP3 na radiu · LAB|Preveri MP3 in radio|Predvajaj enkrat in se vrni na postajo",
    el: "Εργαλεία ραδιοφώνου · LAB|Κατάσταση ραδιοφώνου και τελευταία πηγή|Μπαταρία, ενισχυτής και ρολόι · XML|Wi-Fi, πολλοί χώροι και καθυστέρηση · Αρχεία καταγραφής|Ανακοινώσεις και κουδούνι · LAB|Μονοφωνικός και στερεοφωνικός ήχος · Σύγκριση|Φόρτωση αποθηκευμένων ραδιοφώνων|Έλεγχος κατάστασης στο ραδιόφωνο|Επιλογή δωματίου|Έλεγχος XML|Ανάλυση χρονολογίου|Εκκαθάριση πεδίων|Ακρόαση ειδοποίησης|Ακρόαση κουδουνιού|Σύγκριση στερεοφωνικού και μονοφωνικού ήχου|Σίγαση προεπισκόπησης|Έλεγχος πρόχειρου|Ανακοίνωση MP3 στο ραδιόφωνο · LAB|Έλεγχος MP3 και ραδιοφώνου|Αναπαραγωγή μία φορά και επιστροφή στον σταθμό",
    tr: "Radyo araçları · LAB|Radyo durumu ve son kaynak|Pil, amplifikatör ve saat · XML|Wi-Fi, çoklu oda ve gecikme · Günlükler|Duyurular ve kapı zili · LAB|Mono ve stereo · Karşılaştırma|Kayıtlı radyoları yükle|Radyonun durumunu denetle|Oda seç|XML’i denetle|Zaman çizelgesini incele|Girişleri temizle|Bildirim sesini dinle|Kapı zilini dinle|Stereo ve monoyu karşılaştır|Önizlemenin sesini kapat|Taslağı denetle|Radyoda MP3 duyurusu · LAB|MP3 ve radyoyu kontrol et|Bir kez çal ve istasyona dön",
    ru: "Инструменты радио · LAB|Состояние радио и последний источник|Аккумулятор, усилитель и часы · XML|Wi-Fi, мультирум и задержка · Журналы|Объявления и дверной звонок · LAB|Моно и стерео · Сравнение|Загрузить сохранённые радио|Проверить состояние радио|Выберите комнату|Проверить XML|Проанализировать хронологию|Очистить поля|Прослушать уведомление|Прослушать звонок|Сравнить стерео и моно|Отключить звук предпросмотра|Проверить черновик|MP3-объявление по радио · LAB|Проверить MP3 и радио|Воспроизвести один раз и вернуться к станции",
    uk: "Інструменти радіо · LAB|Стан радіо й останнє джерело|Акумулятор, підсилювач і годинник · XML|Wi-Fi, мультирум і затримка · Журнали|Оголошення та дверний дзвінок · LAB|Моно та стерео · Порівняння|Завантажити збережені радіо|Перевірити стан радіо|Виберіть кімнату|Перевірити XML|Проаналізувати хронологію|Очистити поля|Прослухати сповіщення|Прослухати дзвінок|Порівняти стерео та моно|Вимкнути звук перегляду|Перевірити чернетку|MP3-оголошення на радіо · LAB|Перевірити MP3 та радіо|Відтворити один раз і повернутися до станції",
    ja: "ラジオツール · LAB|ラジオの状態と前回の音源|バッテリー、アンプ、時計 · XML|Wi-Fi、マルチルームと遅延 · ログ|アナウンスとチャイム · LAB|モノラルとステレオ · 聴き比べ|保存したラジオを読み込む|ラジオの状態を確認|部屋を選択|XML を確認|タイムラインを分析|入力を消去|通知音を試聴|チャイムを試聴|ステレオとモノラルを比較|プレビューを消音|下書きを確認|ラジオで MP3 のお知らせを再生 · LAB|MP3 とラジオを確認|1 回再生して元の局に戻る",
    zh: "收音机工具 · LAB|收音机状态和上次的音源|电池、功放和时钟 · XML|Wi-Fi、多房间和延迟 · 日志|通知和门铃 · LAB|单声道与立体声 · 对比|加载已保存的收音机|检查收音机状态|选择房间|检查 XML|分析时间线|清空输入|试听提示音|试听门铃|对比立体声和单声道|预览静音|检查草稿|在收音机上播放 MP3 通知 · LAB|检查 MP3 和收音机|播放一次后返回原电台",
    ko: "라디오 도구 · LAB|라디오 상태 및 마지막 소스|배터리, 앰프 및 시계 · XML|Wi-Fi, 멀티룸 및 지연 · 로그|안내 방송 및 초인종 · LAB|모노 및 스테레오 · 비교|저장된 라디오 불러오기|라디오 상태 확인|방 선택|XML 확인|타임라인 분석|입력 지우기|알림음 미리 듣기|초인종 미리 듣기|스테레오와 모노 비교|미리 듣기 음소거|초안 확인|라디오 MP3 안내 방송 · LAB|MP3 및 라디오 확인|한 번 재생하고 방송으로 돌아가기",
    th: "เครื่องมือวิทยุ · LAB|สถานะวิทยุและแหล่งเสียงล่าสุด|แบตเตอรี่ เครื่องขยายเสียง และนาฬิกา · XML|Wi-Fi หลายห้อง และความหน่วง · บันทึก|ประกาศและกริ่งประตู · LAB|โมโนและสเตอริโอ · เปรียบเทียบ|โหลดวิทยุที่บันทึกไว้|ตรวจสอบสถานะวิทยุ|เลือกห้อง|ตรวจสอบ XML|วิเคราะห์ลำดับเวลา|ล้างข้อมูลที่ป้อน|ฟังเสียงแจ้งเตือน|ฟังเสียงกริ่งประตู|เปรียบเทียบสเตอริโอและโมโน|ปิดเสียงตัวอย่าง|ตรวจสอบฉบับร่าง|ประกาศ MP3 ทางวิทยุ · LAB|ตรวจสอบ MP3 และวิทยุ|เล่นหนึ่งครั้งแล้วกลับไปยังสถานีเดิม",
    "zh-Hant": "收音機工具 · LAB|收音機狀態和上次的音源|電池、擴大機和時鐘 · XML|Wi-Fi、多房間和延遲 · 記錄|通知與門鈴 · LAB|單聲道與立體聲 · 比較|載入已儲存的收音機|檢查收音機狀態|選擇房間|檢查 XML|分析時間軸|清空輸入|試聽提示音|試聽門鈴|比較立體聲與單聲道|預覽靜音|檢查草稿|在收音機上播放 MP3 通知 · LAB|檢查 MP3 與收音機|播放一次後返回原電台",
  };
  // Keep the existing navigation labels first, followed by the status panel
  // in display order. Spaces next to separators belong to the UI fragments.
  const profileRows = {
    de: "Radio |Liste wird geladen …|Kein freigegebenes Radio.|Liste nicht verfügbar.|nicht bestätigt|eingerichtet|nicht eingerichtet|Einrichtung läuft|nicht verfügbar|ein|aus|Einrichtung: |Tonausgabe: |Standby-Uhr: | · Helligkeit |Die Uhr ist eingeschaltet, aber bei Helligkeit 0 möglicherweise unsichtbar.|WLAN|allgemein|Vom Radio gelistete Rückkehrfunktionen: |Letzte Auswahl: |Radio wird gelesen …|Status nicht bestätigt. Gerät, Firmware und Verbindung prüfen.|Einrichtung, Uhr, Mono/Stereo und letzte Auswahl prüfen. Hier wird keine Wiedergabe gestartet.",
    en: "Room |Loading list…|No eligible radio.|Could not load rooms.|unconfirmed|configured|not configured|configuring|not available|on|off|Setup: |Output: |Standby clock: | · Brightness |The clock is enabled but may be invisible at brightness 0.|Wi-Fi|general|Return functions listed by the radio: |Last selection: |Reading radio…|Status unconfirmed. Check the device, firmware and connection.|Check setup, clock, mono/stereo and the last selection. This check never starts playback.",
    fr: "Pièce |Chargement de la liste…|Aucune radio admissible.|Impossible de charger les pièces.|non confirmé|configurée|non configurée|configuration en cours|indisponible|activée|désactivée|Configuration : |Sortie audio : |Horloge de veille : | · Luminosité |L’horloge est activée mais peut rester invisible si la luminosité est à 0.|Wi-Fi|général|Fonctions de retour indiquées par la radio : |Dernière sélection : |Lecture de l’état de la radio…|État non confirmé. Vérifiez la radio, le micrologiciel et la connexion.|Vérifiez la configuration, l’horloge, le mode mono/stéréo et la dernière sélection. Ce contrôle ne lance aucune lecture.",
    es: "Habitación |Cargando lista…|Ninguna radio apta.|No se pudieron cargar las habitaciones.|sin confirmar|configurada|sin configurar|configuración en curso|no disponible|activado|desactivado|Configuración: |Salida de audio: |Reloj en espera: | · Brillo |El reloj está activado, pero con brillo 0 podría no verse.|Wi-Fi|general|Funciones de retorno indicadas por la radio: |Última selección: |Consultando la radio…|Estado sin confirmar. Comprueba la radio, el firmware y la conexión.|Comprueba la configuración, el reloj, el modo mono/estéreo y la última selección. Esta consulta no inicia la reproducción.",
    it: "Stanza |Caricamento elenco…|Nessuna radio idonea.|Impossibile caricare le stanze.|non confermato|configurata|non configurata|configurazione in corso|non disponibile|attivo|disattivato|Configurazione: |Uscita audio: |Orologio in standby: | · Luminosità |L’orologio è attivo ma con luminosità 0 potrebbe non essere visibile.|Wi-Fi|generale|Funzioni di ritorno indicate dalla radio: |Ultima selezione: |Lettura della radio…|Stato non confermato. Verifica radio, firmware e connessione.|Controlla configurazione, orologio, modalità mono/stereo e ultima selezione. Questa verifica non avvia la riproduzione.",
    pt: "Divisão |A carregar lista…|Nenhum rádio elegível.|Não foi possível carregar as divisões.|não confirmado|configurado|não configurado|em configuração|indisponível|ativo|inativo|Configuração: |Saída de áudio: |Relógio em espera: | · Brilho |O relógio está ativo, mas pode ficar invisível com o brilho a 0.|Wi-Fi|geral|Funções de regresso indicadas pelo rádio: |Última seleção: |A consultar o rádio…|Estado não confirmado. Verifique o rádio, o firmware e a ligação.|Verifique a configuração, o relógio, o modo mono/estéreo e a última seleção. Esta consulta não inicia a reprodução.",
    nl: "Kamer |Lijst laden…|Geen geschikte radio.|Kamers laden mislukt.|onbevestigd|ingesteld|niet ingesteld|instellen bezig|niet beschikbaar|aan|uit|Instelling: |Geluidsuitvoer: |Stand-byklok: | · Helderheid |De klok staat aan maar is bij helderheid 0 mogelijk niet zichtbaar.|Wifi|algemeen|Terugkeerfuncties gemeld door de radio: |Laatste keuze: |Radio uitlezen…|Status onbevestigd. Controleer de radio, de firmware en de verbinding.|Controleer de instellingen, de klok, mono/stereo en de laatste keuze. Deze controle start geen weergave.",
    da: "Rum |Indlæser liste…|Ingen egnet radio.|Rummene kunne ikke indlæses.|ikke bekræftet|konfigureret|ikke konfigureret|opsætning i gang|ikke tilgængelig|til|fra|Opsætning: |Lydudgang: |Standbyur: | · Lysstyrke |Uret er slået til, men kan være usynligt ved lysstyrke 0.|Wi-Fi|generelt|Returfunktioner angivet af radioen: |Seneste valg: |Aflæser radio…|Status ikke bekræftet. Kontrollér radio, firmware og forbindelse.|Kontrollér opsætning, ur, mono/stereo og seneste valg. Denne kontrol starter ikke afspilning.",
    sv: "Rum |Läser in listan…|Ingen lämplig radio.|Kunde inte läsa in rummen.|obekräftat|konfigurerad|inte konfigurerad|konfigureras|inte tillgänglig|på|av|Inställning: |Ljudutgång: |Klocka i viloläge: | · Ljusstyrka |Klockan är på men kan vara osynlig vid ljusstyrka 0.|Wi-Fi|allmänt|Returfunktioner som radion anger: |Senaste val: |Läser av radion…|Status ej bekräftad. Kontrollera radio, firmware och anslutning.|Kontrollera inställningar, klocka, mono/stereo och senaste val. Kontrollen startar ingen uppspelning.",
    no: "Rom |Laster liste…|Ingen egnet radio.|Kunne ikke laste rommene.|ikke bekreftet|konfigurert|ikke konfigurert|oppsett pågår|ikke tilgjengelig|på|av|Oppsett: |Lydutgang: |Klokke i standby: | · Lysstyrke |Klokken er på, men kan være usynlig ved lysstyrke 0.|Wi-Fi|generelt|Returfunksjoner oppgitt av radioen: |Siste valg: |Leser av radioen…|Status ikke bekreftet. Sjekk radio, fastvare og tilkobling.|Sjekk oppsett, klokke, mono/stereo og siste valg. Kontrollen starter ikke avspilling.",
    fi: "Huone |Ladataan luetteloa…|Ei soveltuvaa radiota.|Huoneita ei voitu ladata.|ei vahvistettu|määritetty|ei määritetty|määritys käynnissä|ei saatavilla|päällä|pois|Määritys: |Äänilähtö: |Valmiustilan kello: | · Kirkkaus |Kello on käytössä, mutta ei ehkä näy kirkkaudella 0.|Wi-Fi|yleinen|Radion ilmoittamat paluutoiminnot: |Viimeisin valinta: |Luetaan radion tietoja…|Tilaa ei vahvistettu. Tarkista radio, laiteohjelmisto ja yhteys.|Tarkista asetukset, kello, mono/stereo ja viimeisin valinta. Tarkistus ei käynnistä toistoa.",
    pl: "Pokój |Wczytywanie listy…|Brak odpowiedniego radia.|Nie udało się wczytać pokoi.|niepotwierdzone|skonfigurowane|nieskonfigurowane|trwa konfiguracja|niedostępne|włączony|wyłączony|Konfiguracja: |Wyjście dźwięku: |Zegar w trybie czuwania: | · Jasność |Zegar jest włączony, ale przy jasności 0 może być niewidoczny.|Wi-Fi|ogólne|Funkcje powrotu zgłoszone przez radio: |Ostatni wybór: |Odczyt stanu radia…|Stan niepotwierdzony. Sprawdź radio, oprogramowanie sprzętowe i połączenie.|Sprawdź konfigurację, zegar, tryb mono/stereo i ostatni wybór. Ta kontrola nie uruchamia odtwarzania.",
    cs: "Místnost |Načítání seznamu…|Žádné vhodné rádio.|Místnosti se nepodařilo načíst.|nepotvrzeno|nastaveno|nenastaveno|probíhá nastavení|nedostupné|zapnuto|vypnuto|Nastavení: |Zvukový výstup: |Hodiny v pohotovostním režimu: | · Jas |Hodiny jsou zapnuté, ale při jasu 0 nemusí být vidět.|Wi-Fi|obecné|Funkce návratu uvedené rádiem: |Poslední výběr: |Načítání stavu rádia…|Stav nepotvrzen. Zkontrolujte rádio, firmware a připojení.|Ověřte nastavení, hodiny, režim mono/stereo a poslední výběr. Kontrola nespustí přehrávání.",
    sk: "Miestnosť |Načítava sa zoznam…|Žiadne vhodné rádio.|Miestnosti sa nepodarilo načítať.|nepotvrdené|nastavené|nenastavené|prebieha nastavenie|nedostupné|zapnuté|vypnuté|Nastavenie: |Zvukový výstup: |Hodiny v pohotovostnom režime: | · Jas |Hodiny sú zapnuté, ale pri jase 0 ich nemusí byť vidieť.|Wi-Fi|všeobecné|Funkcie návratu uvedené rádiom: |Posledný výber: |Načítava sa stav rádia…|Stav nepotvrdený. Skontrolujte rádio, firmvér a pripojenie.|Skontrolujte nastavenie, hodiny, režim mono/stereo a posledný výber. Kontrola nespustí prehrávanie.",
    hu: "Szoba |Lista betöltése…|Nincs megfelelő rádió.|A szobák betöltése sikertelen.|nincs megerősítve|beállítva|nincs beállítva|beállítás folyamatban|nem érhető el|be|ki|Beállítás: |Hangkimenet: |Készenléti óra: | · Fényerő |Az óra be van kapcsolva, de 0 fényerőnél előfordulhat, hogy nem látható.|Wi-Fi|általános|A rádió által jelzett visszatérési funkciók: |Utolsó választás: |Rádió adatainak beolvasása…|Az állapot nincs megerősítve. Ellenőrizze a rádiót, a firmware-t és a kapcsolatot.|Ellenőrizze a beállítást, az órát, a mono/sztereó módot és az utolsó választást. Az ellenőrzés nem indít lejátszást.",
    ro: "Cameră |Se încarcă lista…|Niciun radio eligibil.|Camerele nu au putut fi încărcate.|neconfirmat|configurat|neconfigurat|în curs de configurare|indisponibil|activat|dezactivat|Configurare: |Ieșire audio: |Ceas în standby: | · Luminozitate |Ceasul este activat, dar la luminozitate 0 ar putea fi invizibil.|Wi-Fi|general|Funcții de revenire indicate de radio: |Ultima selecție: |Se citește starea radioului…|Stare neconfirmată. Verificați radioul, firmware-ul și conexiunea.|Verificați configurarea, ceasul, modul mono/stereo și ultima selecție. Această verificare nu pornește redarea.",
    bg: "Стая |Зареждане на списъка…|Няма подходящо радио.|Стаите не бяха заредени.|непотвърдено|настроено|не е настроено|настройването е в ход|недостъпно|включен|изключен|Настройка: |Аудиоизход: |Часовник в режим на готовност: | · Яркост |Часовникът е включен, но при яркост 0 може да не се вижда.|Wi-Fi|общи|Функции за връщане, посочени от радиото: |Последен избор: |Четене на състоянието на радиото…|Състоянието не е потвърдено. Проверете радиото, фърмуера и връзката.|Проверете настройката, часовника, режима моно/стерео и последния избор. Проверката не стартира възпроизвеждане.",
    hr: "Soba |Učitavanje popisa…|Nema prikladnog radija.|Nije moguće učitati sobe.|nepotvrđeno|postavljeno|nije postavljeno|postavljanje u tijeku|nedostupno|uključen|isključen|Postavljanje: |Audioizlaz: |Sat u stanju čekanja: | · Svjetlina |Sat je uključen, ali uz svjetlinu 0 možda neće biti vidljiv.|Wi-Fi|općenito|Funkcije povratka koje navodi radio: |Zadnji odabir: |Čitanje stanja radija…|Stanje nije potvrđeno. Provjerite radio, ugrađeni softver i vezu.|Provjerite postavke, sat, način mono/stereo i zadnji odabir. Ova provjera ne pokreće reprodukciju.",
    sl: "Soba |Nalaganje seznama…|Ni primernega radia.|Sob ni bilo mogoče naložiti.|nepotrjeno|nastavljeno|ni nastavljeno|nastavitev poteka|ni na voljo|vklopljena|izklopljena|Nastavitev: |Zvočni izhod: |Ura v pripravljenosti: | · Svetlost |Ura je vklopljena, vendar pri svetlosti 0 morda ne bo vidna.|Wi-Fi|splošno|Funkcije vrnitve, ki jih navaja radio: |Zadnja izbira: |Branje stanja radia…|Stanje ni potrjeno. Preverite radio, vdelano programsko opremo in povezavo.|Preverite nastavitev, uro, način mono/stereo in zadnjo izbiro. Preverjanje ne zažene predvajanja.",
    el: "Δωμάτιο |Φόρτωση λίστας…|Δεν υπάρχει κατάλληλο ραδιόφωνο.|Αδυναμία φόρτωσης δωματίων.|ανεπιβεβαίωτο|ρυθμισμένο|δεν έχει ρυθμιστεί|ρύθμιση σε εξέλιξη|μη διαθέσιμο|ενεργό|ανενεργό|Ρύθμιση: |Έξοδος ήχου: |Ρολόι αναμονής: | · Φωτεινότητα |Το ρολόι είναι ενεργό, αλλά ίσως να μη φαίνεται με φωτεινότητα 0.|Wi-Fi|γενικά|Λειτουργίες επιστροφής που αναφέρει το ραδιόφωνο: |Τελευταία επιλογή: |Ανάγνωση κατάστασης ραδιοφώνου…|Μη επιβεβαιωμένη κατάσταση. Ελέγξτε το ραδιόφωνο, το υλικολογισμικό και τη σύνδεση.|Ελέγξτε τη ρύθμιση, το ρολόι, τη μονοφωνική ή στερεοφωνική λειτουργία και την τελευταία επιλογή. Ο έλεγχος δεν ξεκινά αναπαραγωγή.",
    tr: "Oda |Liste yükleniyor…|Uygun radyo yok.|Odalar yüklenemedi.|doğrulanmadı|yapılandırıldı|yapılandırılmadı|yapılandırılıyor|kullanılamıyor|açık|kapalı|Kurulum: |Ses çıkışı: |Bekleme saati: | · Parlaklık |Saat açık ancak parlaklık 0 iken görünmeyebilir.|Wi-Fi|genel|Radyonun bildirdiği geri dönüş işlevleri: |Son seçim: |Radyo durumu okunuyor…|Durum doğrulanmadı. Radyoyu, aygıt yazılımını ve bağlantıyı kontrol edin.|Kurulumu, saati, mono/stereo modunu ve son seçimi kontrol edin. Bu işlem çalmayı başlatmaz.",
    ru: "Комната |Загрузка списка…|Нет подходящего радио.|Не удалось загрузить комнаты.|не подтверждено|настроено|не настроено|идёт настройка|недоступно|включены|выключены|Настройка: |Аудиовыход: |Часы в режиме ожидания: | · Яркость |Часы включены, но при яркости 0 их может быть не видно.|Wi-Fi|общие|Функции возврата по данным радио: |Последний выбор: |Чтение состояния радио…|Состояние не подтверждено. Проверьте радио, прошивку и соединение.|Проверьте настройку, часы, режим моно/стерео и последний выбор. Проверка не запускает воспроизведение.",
    uk: "Кімната |Завантаження списку…|Немає відповідного радіо.|Не вдалося завантажити кімнати.|не підтверджено|налаштовано|не налаштовано|триває налаштування|недоступно|увімкнено|вимкнено|Налаштування: |Аудіовихід: |Годинник у режимі очікування: | · Яскравість |Годинник увімкнено, але за яскравості 0 його може бути не видно.|Wi-Fi|загальні|Функції повернення за даними радіо: |Останній вибір: |Читання стану радіо…|Стан не підтверджено. Перевірте радіо, прошивку та з’єднання.|Перевірте налаштування, годинник, режим моно/стерео й останній вибір. Перевірка не запускає відтворення.",
    ja: "部屋 |一覧を読み込み中…|対象のラジオがありません。|部屋を読み込めませんでした。|未確認|設定済み|未設定|設定中|利用不可|オン|オフ|設定：|音声出力：|待機時の時計：| · 明るさ |時計はオンですが、明るさが 0 だと見えないことがあります。|Wi-Fi|一般|ラジオが示す復帰機能：|前回の選択：|ラジオの状態を読み取り中…|状態を確認できません。ラジオ、ファームウェア、接続を確認してください。|設定、時計、モノラル／ステレオ、前回の選択を確認します。この確認で再生は始まりません。",
    zh: "房间 |正在加载列表…|没有符合条件的收音机。|无法加载房间。|未确认|已配置|未配置|正在配置|不可用|开|关|设置：|音频输出：|待机时钟：| · 亮度 |时钟已开启，但亮度为 0 时可能看不到。|Wi-Fi|常规|收音机列出的恢复功能：|上次选择：|正在读取收音机状态…|状态未确认。请检查收音机、固件和连接。|检查设置、时钟、单声道/立体声模式和上次选择。此检查不会开始播放。",
    ko: "방 |목록 불러오는 중…|해당하는 라디오가 없습니다.|방을 불러오지 못했습니다.|미확인|설정됨|설정 안 됨|설정 중|사용 불가|켜짐|꺼짐|설정: |오디오 출력: |대기 모드 시계: | · 밝기 |시계가 켜져 있지만 밝기가 0이면 보이지 않을 수 있습니다.|Wi-Fi|일반|라디오가 표시한 복귀 기능: |마지막 선택: |라디오 상태 읽는 중…|상태를 확인하지 못했습니다. 라디오, 펌웨어 및 연결을 확인하세요.|설정, 시계, 모노/스테레오 및 마지막 선택을 확인합니다. 이 확인으로 재생이 시작되지는 않습니다.",
    th: "ห้อง |กำลังโหลดรายการ…|ไม่มีวิทยุที่เข้าเกณฑ์|โหลดห้องไม่ได้|ยังไม่ยืนยัน|ตั้งค่าแล้ว|ยังไม่ได้ตั้งค่า|กำลังตั้งค่า|ไม่พร้อมใช้งาน|เปิด|ปิด|การตั้งค่า: |เอาต์พุตเสียง: |นาฬิกาในโหมดสแตนด์บาย: | · ความสว่าง |นาฬิกาเปิดอยู่ แต่อาจมองไม่เห็นเมื่อความสว่างเป็น 0|Wi-Fi|ทั่วไป|ฟังก์ชันกลับไปเล่นต่อที่วิทยุระบุ: |ตัวเลือกครั้งล่าสุด: |กำลังอ่านสถานะวิทยุ…|ยังไม่ยืนยันสถานะ โปรดตรวจสอบวิทยุ เฟิร์มแวร์ และการเชื่อมต่อ|ตรวจสอบการตั้งค่า นาฬิกา โหมดโมโน/สเตอริโอ และตัวเลือกครั้งล่าสุด การตรวจสอบนี้จะไม่เริ่มเล่น",
    "zh-Hant": "房間 |正在載入清單…|沒有符合條件的收音機。|無法載入房間。|未確認|已設定|未設定|設定中|無法使用|開啟|關閉|設定：|音訊輸出：|待機時鐘：| · 亮度 |時鐘已開啟，但亮度為 0 時可能看不到。|Wi-Fi|一般|收音機列出的返回功能：|上次選擇：|正在讀取收音機狀態…|狀態尚未確認。請檢查收音機、韌體及連線。|檢查設定、時鐘、單聲道／立體聲模式和上次選擇。這項檢查不會開始播放。",
  };
  const labels = Object.fromEntries(Object.entries(rows).map(([lang, value]) =>
    [lang, [...value.split("|"), ...profileRows[lang].split("|")]]));
  const index = new Map(labels.en.map((text, position) => [text, position]));
  i.radioLabels = labels;
  i.radioCopy = (language, de, en) => {
    const lang = i.normalizeLanguage(language);
    if (lang === "de") return de;
    if (lang === "en") return en;
    const key = index.get(en);
    if (key !== undefined) return labels[lang]?.[key] || en;
    if (en === "Yes" || en === "No") return i.vocabulary[lang][en.toLowerCase()];
    if (en === "Stop") return i.extraTerms[lang][1];
    if (en === "Select a radio") return i.vocabulary[lang].select;
    return en;
  };
})();
