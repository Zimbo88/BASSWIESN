// Short navigation labels only. Never translate radio names or protocol values.
const rows = {
  de: "Radiozentrale|Gerät|Bereich|Liste neu laden|Kein Gerät|Wiedergabe & Display|Räume & Synchronisation|Wecker & Automatik|Musik-Tagebuch|Netzwerk & Diagnose|Ton & Ansagen|Lokaler Radioempfang|Tastenaktionen",
  en: "Radio hub|Device|Section|Refresh list|No device|Now playing & display|Rooms & sync|Alarms & automation|Music diary|Network & diagnostics|Sound & alerts|Local radio|Button actions",
  fr: "Centre radio|Appareil|Rubrique|Actualiser la liste|Aucun appareil|Lecture et affichage|Pièces et synchronisation|Réveils et automatisation|Journal musical|Réseau et diagnostic|Son et annonces|Radio locale|Actions des touches",
  es: "Centro de radio|Dispositivo|Sección|Actualizar lista|Sin dispositivos|Reproducción y pantalla|Salas y sincronización|Alarmas y automatización|Diario musical|Red y diagnóstico|Sonido y avisos|Radio local|Acciones de los botones",
  it: "Centro radio|Dispositivo|Sezione|Aggiorna elenco|Nessun dispositivo|Riproduzione e schermo|Stanze e sincronizzazione|Sveglie e automazioni|Diario musicale|Rete e diagnostica|Audio e annunci|Radio locale|Azioni dei tasti",
  pt: "Central de rádio|Dispositivo|Secção|Atualizar lista|Sem dispositivos|Reprodução e ecrã|Salas e sincronização|Alarmes e automação|Diário musical|Rede e diagnóstico|Som e avisos|Rádio local|Ações dos botões",
  nl: "Radiobeheer|Apparaat|Onderdeel|Lijst vernieuwen|Geen apparaat|Afspelen en scherm|Kamers en synchronisatie|Wekkers en automatisering|Muziekdagboek|Netwerk en diagnose|Geluid en meldingen|Lokale radio|Knopacties",
  da: "Radiocentral|Enhed|Område|Opdater liste|Ingen enhed|Afspilning og skærm|Rum og synkronisering|Alarmer og automatisering|Musikdagbog|Netværk og diagnose|Lyd og beskeder|Lokalradio|Knapfunktioner",
  sv: "Radiocentral|Enhet|Avsnitt|Uppdatera listan|Ingen enhet|Uppspelning och skärm|Rum och synkronisering|Larm och automatisering|Musikdagbok|Nätverk och diagnostik|Ljud och meddelanden|Lokalradio|Knappfunktioner",
  no: "Radiosentral|Enhet|Seksjon|Oppdater liste|Ingen enhet|Avspilling og skjerm|Rom og synkronisering|Alarmer og automatisering|Musikkdagbok|Nettverk og diagnostikk|Lyd og meldinger|Lokalradio|Knappefunksjoner",
  fi: "Radiokeskus|Laite|Osio|Päivitä luettelo|Ei laitetta|Toisto ja näyttö|Huoneet ja synkronointi|Herätykset ja automaatio|Musiikkipäiväkirja|Verkko ja diagnostiikka|Ääni ja ilmoitukset|Paikallisradio|Painiketoiminnot",
  pl: "Centrum radia|Urządzenie|Sekcja|Odśwież listę|Brak urządzenia|Odtwarzanie i ekran|Pokoje i synchronizacja|Budzik i automatyzacja|Dziennik muzyczny|Sieć i diagnostyka|Dźwięk i komunikaty|Radio lokalne|Funkcje przycisków",
  cs: "Správa rádia|Zařízení|Sekce|Obnovit seznam|Žádné zařízení|Přehrávání a displej|Místnosti a synchronizace|Budíky a automatizace|Hudební deník|Síť a diagnostika|Zvuk a hlášení|Místní rádio|Funkce tlačítek",
  sk: "Správa rádia|Zariadenie|Sekcia|Obnoviť zoznam|Žiadne zariadenie|Prehrávanie a displej|Miestnosti a synchronizácia|Budíky a automatizácia|Hudobný denník|Sieť a diagnostika|Zvuk a hlásenia|Miestne rádio|Funkcie tlačidiel",
  hu: "Rádióközpont|Eszköz|Terület|Lista frissítése|Nincs eszköz|Lejátszás és kijelző|Szobák és szinkronizálás|Ébresztők és automatizálás|Zenei napló|Hálózat és diagnosztika|Hang és értesítések|Helyi rádió|Gombfunkciók",
  ro: "Centru radio|Dispozitiv|Secțiune|Actualizează lista|Niciun dispozitiv|Redare și afișaj|Camere și sincronizare|Alarme și automatizare|Jurnal muzical|Rețea și diagnosticare|Sunet și anunțuri|Radio local|Acțiuni butoane",
  bg: "Радиоцентър|Устройство|Раздел|Обнови списъка|Няма устройство|Възпроизвеждане и екран|Стаи и синхронизиране|Аларми и автоматизация|Музикален дневник|Мрежа и диагностика|Звук и съобщения|Местно радио|Функции на бутоните",
  hr: "Upravljanje radiom|Uređaj|Odjeljak|Osvježi popis|Nema uređaja|Reprodukcija i zaslon|Prostorije i sinkronizacija|Alarmi i automatizacija|Glazbeni dnevnik|Mreža i dijagnostika|Zvuk i obavijesti|Lokalni radio|Funkcije tipki",
  sl: "Upravljanje radia|Naprava|Razdelek|Osveži seznam|Ni naprave|Predvajanje in zaslon|Prostori in sinhronizacija|Budilke in avtomatizacija|Glasbeni dnevnik|Omrežje in diagnostika|Zvok in obvestila|Lokalni radio|Funkcije tipk",
  el: "Κέντρο ραδιοφώνου|Συσκευή|Ενότητα|Ανανέωση λίστας|Καμία συσκευή|Αναπαραγωγή και οθόνη|Δωμάτια και συγχρονισμός|Ξυπνητήρια και αυτοματισμοί|Μουσικό ημερολόγιο|Δίκτυο και διάγνωση|Ήχος και ανακοινώσεις|Τοπικό ραδιόφωνο|Λειτουργίες πλήκτρων",
  tr: "Radyo merkezi|Cihaz|Bölüm|Listeyi yenile|Cihaz yok|Oynatma ve ekran|Odalar ve eşitleme|Alarmlar ve otomasyon|Müzik günlüğü|Ağ ve tanılama|Ses ve duyurular|Yerel radyo|Tuş işlevleri",
  ru: "Управление радио|Устройство|Раздел|Обновить список|Нет устройств|Воспроизведение и экран|Комнаты и синхронизация|Будильники и автоматизация|Музыкальный дневник|Сеть и диагностика|Звук и объявления|Местное радио|Функции кнопок",
  uk: "Керування радіо|Пристрій|Розділ|Оновити список|Немає пристроїв|Відтворення й екран|Кімнати та синхронізація|Будильники й автоматизація|Музичний щоденник|Мережа й діагностика|Звук і оголошення|Місцеве радіо|Функції кнопок",
  ja: "ラジオ管理|機器|項目|一覧を更新|機器なし|再生と表示|部屋と同期|アラームと自動化|再生履歴|ネットワークと診断|音質とアナウンス|ローカルラジオ|ボタン操作",
  zh: "电台控制中心|设备|功能|刷新列表|无设备|播放与显示|房间与同步|闹钟与自动化|音乐日记|网络与诊断|音效与播报|本地广播|按键操作",
  "zh-Hant": "電台控制中心|裝置|功能|重新整理清單|無裝置|播放與顯示|房間與同步|鬧鐘與自動化|音樂日記|網路與診斷|音效與播報|本地廣播|按鍵操作",
  ko: "라디오 관리|기기|메뉴|목록 새로 고침|기기 없음|재생 및 화면|방 및 동기화|알람 및 자동화|음악 일지|네트워크 및 진단|소리 및 안내|지역 라디오|버튼 동작",
  th: "ศูนย์ควบคุมวิทยุ|อุปกรณ์|หมวด|รีเฟรชรายการ|ไม่มีอุปกรณ์|การเล่นและหน้าจอ|ห้องและการซิงค์|นาฬิกาปลุกและระบบอัตโนมัติ|บันทึกเพลง|เครือข่ายและการวินิจฉัย|เสียงและประกาศ|วิทยุท้องถิ่น|การทำงานของปุ่ม",
};

export const sections = Object.freeze(["player","scenes","automation","diary","network","audio","reception","buttons"]);
const keys = ["title","device","section","refresh","empty",...sections];
const catalogue = new Map(Object.entries(rows).map(([lang,row]) => {
  const values = row.split("|");
  return [lang, Object.freeze(Object.fromEntries(keys.map((key,i) => [key,values[i]])))];
}));
export const languages = Object.freeze([...catalogue.keys()]);
export const navigation = lang => catalogue.get(lang) ?? catalogue.get("en");
