from datetime import datetime
import re
import tkinter as tk
from tkinter import ttk, messagebox
import customtkinter as ctk
import cv2
from PIL import Image
import mysql.connector
from mysql.connector import Error


# ==========================================
# CONFIGURATION MYSQL & CAPACITÉ PARKING
# ==========================================
DB_CONFIG = {
    "host": "localhost",
    "user": "root",
    "password": "",
    "database": "parking_intelligent",
    "charset": "utf8mb4",
}

CAPACITE_PARKING = 30

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")


# ==========================================
# PALETTE COULEURS MODERNE (SLATE / EMERALD / AMBER)
# ==========================================
BG_MAIN = "#0B1120"
BG_CARD = "#111827"
BG_SUBCARD = "#1E293B"
BORDER_COLOR = "#1F2937"
TEXT_PRIMARY = "#F8FAFC"
TEXT_MUTED = "#94A3B8"
ACCENT_BLUE = "#3B82F6"
ACCENT_GREEN = "#10B981"
ACCENT_AMBER = "#F59E0B"
ACCENT_RED = "#EF4444"


def get_db_connection():
    return mysql.connector.connect(**DB_CONFIG)


# ==========================================
# TRAITEMENT IMAGE / DÉTECTION / OCR
# ==========================================
def normaliser_plaque(texte: str) -> str:
    return re.sub(r"\s+", " ", texte.strip())


def ameliorer_image_plaque(roi_bgr):
    gray = cv2.cvtColor(roi_bgr, cv2.COLOR_BGR2GRAY)
    gray = cv2.resize(gray, None, fx=2.0, fy=2.0, interpolation=cv2.INTER_CUBIC)
    denoised = cv2.bilateralFilter(gray, 9, 75, 75)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    enhanced = clahe.apply(denoised)
    thresh = cv2.adaptiveThreshold(
        enhanced,
        255,
        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY,
        11,
        2,
    )
    return enhanced, thresh


def extraire_plaque_ocr(roi_bgr) -> str:
    """
    Point d'entrée pour ton moteur OCR (EasyOCR ou Tesseract) pour lire les plaques tunisiennes.
    """
    if roi_bgr is None or roi_bgr.size == 0:
        return ""
    _, _ = ameliorer_image_plaque(roi_bgr)
    return ""


def analyser_frame(frame_bgr, voie: str = "ENTREE"):
    """
    Détecteur visuel dédié à chaque voie ('ENTREE' ou 'SORTIE').
    """
    annotated = frame_bgr.copy()
    h, w, _ = annotated.shape

    est_entree = voie.upper() == "ENTREE"
    c_vehicule = (16, 185, 129) if est_entree else (245, 158, 11)
    c_plaque = (59, 130, 246) if est_entree else (239, 68, 68)
    label = "VOIE ENTREE" if est_entree else "VOIE SORTIE"

    # Cadre véhicule
    vx1, vy1, vx2, vy2 = int(w * 0.12), int(h * 0.12), int(w * 0.88), int(h * 0.88)
    cv2.rectangle(annotated, (vx1, vy1), (vx2, vy2), c_vehicule, 2)
    cv2.putText(
        annotated,
        label,
        (vx1 + 6, max(24, vy1 - 8)),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.65,
        c_vehicule,
        2,
    )

    # Zone plaque
    px1, py1, px2, py2 = int(w * 0.28), int(h * 0.56), int(w * 0.72), int(h * 0.78)
    cv2.rectangle(annotated, (px1, py1), (px2, py2), c_plaque, 2)
    cv2.putText(
        annotated,
        "ZONE PLAQUE",
        (px1, max(20, py1 - 6)),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.5,
        c_plaque,
        2,
    )

    roi_plaque = frame_bgr[py1:py2, px1:px2]
    plaque_lue = normaliser_plaque(extraire_plaque_ocr(roi_plaque))

    if plaque_lue:
        cv2.putText(
            annotated,
            plaque_lue,
            (px1, min(h - 10, py2 + 24)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.7,
            (250, 204, 21),
            2,
        )

    return annotated, roi_plaque, plaque_lue


# ==========================================
# OPÉRATIONS MYSQL
# ==========================================
def compter_vehicules_presents() -> int:
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM pointages WHERE statut = 'EN_COURS'")
    total = cur.fetchone()[0]
    cur.close()
    conn.close()
    return int(total)


def compter_sorties_aujourdhui() -> int:
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute(
        """
        SELECT COUNT(*)
        FROM pointages
        WHERE statut = 'TERMINE' AND DATE(date_sortie) = CURDATE()
        """
    )
    total = cur.fetchone()[0]
    cur.close()
    conn.close()
    return int(total)


def enregistrer_entree(plaque: str):
    plaque = normaliser_plaque(plaque)
    if not plaque:
        return False, "Veuillez saisir ou scanner une plaque d'entrée."

    try:
        conn = get_db_connection()
        cur = conn.cursor()

        cur.execute("SELECT COUNT(*) FROM pointages WHERE statut = 'EN_COURS'")
        presents = cur.fetchone()[0]
        if presents >= CAPACITE_PARKING:
            cur.close()
            conn.close()
            return False, f"Parking complet ({presents}/{CAPACITE_PARKING} places)."

        cur.execute(
            """
            SELECT id_pointage
            FROM pointages
            WHERE immatriculation = %s AND statut = 'EN_COURS'
            LIMIT 1
            """,
            (plaque,),
        )
        if cur.fetchone():
            cur.close()
            conn.close()
            return False, f"Le véhicule {plaque} est déjà stationné à l'intérieur."

        maintenant = datetime.now()
        cur.execute("INSERT IGNORE INTO vehicules (immatriculation) VALUES (%s)", (plaque,))
        cur.execute(
            """
            INSERT INTO pointages (immatriculation, date_entree, statut)
            VALUES (%s, %s, 'EN_COURS')
            """,
            (plaque, maintenant),
        )
        conn.commit()
        cur.close()
        conn.close()
        return True, f"Entrée validée : {plaque} à {maintenant:%H:%M:%S}"
    except Error as e:
        return False, f"Erreur MySQL : {e}"


def enregistrer_sortie(plaque: str):
    plaque = normaliser_plaque(plaque)
    if not plaque:
        return False, "Veuillez saisir ou scanner une plaque de sortie."

    try:
        conn = get_db_connection()
        cur = conn.cursor()

        cur.execute(
            """
            SELECT id_pointage, date_entree
            FROM pointages
            WHERE immatriculation = %s AND statut = 'EN_COURS'
            ORDER BY id_pointage DESC
            LIMIT 1
            """,
            (plaque,),
        )
        row = cur.fetchone()
        if not row:
            cur.close()
            conn.close()
            return False, f"Aucun véhicule actif trouvé avec la plaque {plaque}."

        pointage_id, dt_entree = row
        dt_sortie = datetime.now()
        duree_minutes = max(0, int((dt_sortie - dt_entree).total_seconds() // 60))

        cur.execute(
            """
            UPDATE pointages
            SET date_sortie = %s, duree_minutes = %s, statut = 'TERMINE'
            WHERE id_pointage = %s
            """,
            (dt_sortie, duree_minutes, pointage_id),
        )
        conn.commit()
        cur.close()
        conn.close()

        heures, minutes = divmod(duree_minutes, 60)
        return True, f"Sortie validée : {plaque} — Durée : {heures}h {minutes:02d}min"
    except Error as e:
        return False, f"Erreur MySQL : {e}"


def charger_historique(filtre_plaque: str = "", filtre_statut: str = "Tous"):
    filtre_plaque = normaliser_plaque(filtre_plaque)
    conn = get_db_connection()
    cur = conn.cursor()

    conditions = []
    params = []

    if filtre_plaque:
        conditions.append("immatriculation LIKE %s")
        params.append(f"%{filtre_plaque}%")

    if filtre_statut == "En cours":
        conditions.append("statut = 'EN_COURS'")
    elif filtre_statut == "Terminés":
        conditions.append("statut = 'TERMINE'")

    where_sql = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    query = f"""
        SELECT id_pointage, immatriculation, date_entree, date_sortie, duree_minutes, statut
        FROM pointages
        {where_sql}
        ORDER BY id_pointage DESC
    """
    cur.execute(query, tuple(params))
    rows = cur.fetchall()
    cur.close()
    conn.close()
    return rows


# ==========================================
# INTERFACE MODERNE & INTUITIVE
# ==========================================
class SmartParkingUI(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("SmartParking TN — Gestion Intelligente")
        self.geometry("1420x860")
        self.minsize(1160, 740)
        self.configure(fg_color=BG_MAIN)

        # Caméras
        self.cap_entree = None
        self.idx_entree = None
        self.active_entree = False
        self.last_frame_entree = None

        self.cap_sortie = None
        self.idx_sortie = None
        self.active_sortie = False
        self.last_frame_sortie = None

        # Variables UI
        self.plaque_entree_var = tk.StringVar()
        self.plaque_sortie_var = tk.StringVar()
        self.recherche_var = tk.StringVar()
        self.filtre_statut_var = tk.StringVar(value="Tous")
        self.status_var = tk.StringVar(value="● Système connecté à MySQL")
        self.same_cam_var = tk.BooleanVar(value=False)

        self.kpi_presents_var = tk.StringVar(value="0")
        self.kpi_sorties_var = tk.StringVar(value="0")
        self.kpi_libres_var = tk.StringVar(value=f"{CAPACITE_PARKING}")
        self.kpi_taux_var = tk.StringVar(value="0%")

        self._style_treeview()
        self._build_layout()
        self.actualiser_donnees()

    def _style_treeview(self):
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure(
            "Modern.Treeview",
            background=BG_SUBCARD,
            foreground=TEXT_PRIMARY,
            fieldbackground=BG_SUBCARD,
            rowheight=36,
            borderwidth=0,
            font=("Segoe UI", 10),
        )
        style.configure(
            "Modern.Treeview.Heading",
            background=BG_CARD,
            foreground=TEXT_MUTED,
            relief="flat",
            font=("Segoe UI", 10, "bold"),
        )
        style.map(
            "Modern.Treeview",
            background=[("selected", ACCENT_BLUE)],
            foreground=[("selected", "#FFFFFF")],
        )

    def _build_layout(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        # 1. BARRE SUPÉRIEURE (HEADER)
        navbar = ctk.CTkFrame(self, fg_color=BG_CARD, corner_radius=16, border_width=1, border_color=BORDER_COLOR)
        navbar.grid(row=0, column=0, sticky="ew", padx=20, pady=(16, 12))
        navbar.grid_columnconfigure(1, weight=1)

        brand_box = ctk.CTkFrame(navbar, fg_color="transparent")
        brand_box.grid(row=0, column=0, padx=20, pady=12, sticky="w")

        ctk.CTkLabel(
            brand_box,
            text="🅿️ SmartParking",
            font=ctk.CTkFont(size=21, weight="bold"),
            text_color=TEXT_PRIMARY,
        ).pack(side="left")

        ctk.CTkLabel(
            brand_box,
            text="  •  Contrôle Entrée / Sortie",
            font=ctk.CTkFont(size=13),
            text_color=TEXT_MUTED,
        ).pack(side="left", pady=(3, 0))

        # Sélecteur de vue simple (2 onglets)
        self.nav_tabs = ctk.CTkSegmentedButton(
            navbar,
            values=["🎥 Caméras & Détection", "📋 Historique & Recherche"],
            command=self._changer_vue,
            font=ctk.CTkFont(size=13, weight="bold"),
            height=36,
            corner_radius=10,
            selected_color=ACCENT_BLUE,
            selected_hover_color="#2563EB",
        )
        self.nav_tabs.set("🎥 Caméras & Détection")
        self.nav_tabs.grid(row=0, column=1, pady=12)

        # Boutons rapides à droite
        actions_top = ctk.CTkFrame(navbar, fg_color="transparent")
        actions_top.grid(row=0, column=2, padx=20, pady=12, sticky="e")

        ctk.CTkButton(
            actions_top,
            text="▶ Ouvrir 2 Caméras",
            height=36,
            corner_radius=10,
            fg_color=ACCENT_GREEN,
            hover_color="#059669",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self.ouvrir_deux_cameras,
        ).pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            actions_top,
            text="⏹ Stop",
            height=36,
            width=72,
            corner_radius=10,
            fg_color=BG_SUBCARD,
            hover_color="#334155",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self.arreter_deux_cameras,
        ).pack(side="left")

        # 2. CARTES KPI (4 INDICATEURS CLAIRS)
        kpi_row = ctk.CTkFrame(self, fg_color="transparent")
        kpi_row.grid(row=1, column=0, sticky="ew", padx=20, pady=(0, 12))
        for i in range(4):
            kpi_row.grid_columnconfigure(i, weight=1)

        self._creer_carte_kpi(kpi_row, 0, "🚗 Véhicules présents", self.kpi_presents_var, "#38BDF8")
        self._creer_carte_kpi(kpi_row, 1, "🅿️ Places disponibles", self.kpi_libres_var, ACCENT_GREEN)
        self._creer_carte_kpi(kpi_row, 2, "🏁 Sorties aujourd'hui", self.kpi_sorties_var, ACCENT_AMBER)
        self._creer_carte_kpi(kpi_row, 3, "📊 Taux d'occupation", self.kpi_taux_var, "#A78BFA")

        # 3. CONTENEUR DES VUES
        self.container = ctk.CTkFrame(self, fg_color="transparent")
        self.container.grid(row=2, column=0, sticky="nsew", padx=20, pady=(0, 10))
        self.container.grid_columnconfigure(0, weight=1)
        self.container.grid_rowconfigure(0, weight=1)

        self.vue_cameras = self._construire_vue_cameras(self.container)
        self.vue_historique = self._construire_vue_historique(self.container)

        self.vue_cameras.grid(row=0, column=0, sticky="nsew")

        # 4. BARRE D'ÉTAT EN BAS
        footer = ctk.CTkFrame(self, fg_color=BG_CARD, corner_radius=12, height=38)
        footer.grid(row=3, column=0, sticky="ew", padx=20, pady=(0, 14))
        footer.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            footer,
            textvariable=self.status_var,
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color="#38BDF8",
        ).grid(row=0, column=0, padx=16, pady=7, sticky="w")

        ctk.CTkCheckBox(
            footer,
            text="Mode test 1 seule webcam (partager la même caméra)",
            variable=self.same_cam_var,
            font=ctk.CTkFont(size=12),
            text_color=TEXT_MUTED,
        ).grid(row=0, column=1, padx=16, pady=7, sticky="e")

    def _creer_carte_kpi(self, parent, col, titre, var, couleur):
        card = ctk.CTkFrame(parent, fg_color=BG_CARD, corner_radius=14, border_width=1, border_color=BORDER_COLOR)
        card.grid(row=0, column=col, sticky="ew", padx=(0 if col == 0 else 6, 0 if col == 3 else 6))

        ctk.CTkLabel(
            card,
            text=titre,
            font=ctk.CTkFont(size=12),
            text_color=TEXT_MUTED,
        ).pack(anchor="w", padx=16, pady=(12, 2))

        ctk.CTkLabel(
            card,
            textvariable=var,
            font=ctk.CTkFont(size=24, weight="bold"),
            text_color=couleur,
        ).pack(anchor="w", padx=16, pady=(0, 12))

    def _construire_vue_cameras(self, parent):
        frame = ctk.CTkFrame(parent, fg_color="transparent")
        frame.grid_columnconfigure(0, weight=1)
        frame.grid_columnconfigure(1, weight=1)
        frame.grid_rowconfigure(0, weight=1)

        # --- CARTE VOIE ENTRÉE ---
        card_e = ctk.CTkFrame(frame, fg_color=BG_CARD, corner_radius=16, border_width=1, border_color=BORDER_COLOR)
        card_e.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        card_e.grid_columnconfigure(0, weight=1)
        card_e.grid_rowconfigure(1, weight=1)

        top_e = ctk.CTkFrame(card_e, fg_color="transparent")
        top_e.grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 10))
        top_e.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            top_e,
            text="🟢 VOIE ENTRÉE — Détecteur Arrivée",
            font=ctk.CTkFont(size=15, weight="bold"),
            text_color=ACCENT_GREEN,
        ).grid(row=0, column=0, sticky="w")

        ctk.CTkButton(top_e, text="Ouvrir", width=70, height=30, corner_radius=8, command=self.ouvrir_camera_entree).grid(row=0, column=1, padx=3)
        ctk.CTkButton(top_e, text="Stop", width=60, height=30, corner_radius=8, fg_color=ACCENT_RED, hover_color="#DC2626", command=self.arreter_camera_entree).grid(row=0, column=2, padx=3)
        ctk.CTkButton(top_e, text="Lire OCR", width=80, height=30, corner_radius=8, fg_color=ACCENT_BLUE, hover_color="#2563EB", command=self.lire_ocr_entree).grid(row=0, column=3, padx=(3, 0))

        self.lbl_video_entree = ctk.CTkLabel(
            card_e,
            text="Caméra ENTRÉE en attente\nCliquez sur « Ouvrir » pour démarrer",
            corner_radius=12,
            fg_color=BG_MAIN,
            text_color=TEXT_MUTED,
            font=ctk.CTkFont(size=13),
        )
        self.lbl_video_entree.grid(row=1, column=0, sticky="nsew", padx=16, pady=(0, 12))

        form_e = ctk.CTkFrame(card_e, fg_color=BG_SUBCARD, corner_radius=12)
        form_e.grid(row=2, column=0, sticky="ew", padx=16, pady=(0, 16))
        form_e.grid_columnconfigure(1, weight=1)

        self.lbl_roi_entree = ctk.CTkLabel(
            form_e,
            text="Plaque\nEntrée",
            width=130,
            height=56,
            corner_radius=8,
            fg_color=BG_MAIN,
            text_color=TEXT_MUTED,
            font=ctk.CTkFont(size=11),
        )
        self.lbl_roi_entree.grid(row=0, column=0, padx=12, pady=12)

        entry_e = ctk.CTkEntry(
            form_e,
            textvariable=self.plaque_entree_var,
            placeholder_text="Ex : 183 تونس 4567",
            height=42,
            corner_radius=10,
            font=ctk.CTkFont(size=14, weight="bold"),
        )
        entry_e.grid(row=0, column=1, sticky="ew", padx=(0, 10), pady=12)
        entry_e.bind("<Return>", lambda _e: self.action_entree())

        ctk.CTkButton(
            form_e,
            text="✓ Valider Entrée",
            height=42,
            width=145,
            corner_radius=10,
            fg_color=ACCENT_GREEN,
            hover_color="#059669",
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self.action_entree,
        ).grid(row=0, column=2, padx=(0, 12), pady=12)

        # --- CARTE VOIE SORTIE ---
        card_s = ctk.CTkFrame(frame, fg_color=BG_CARD, corner_radius=16, border_width=1, border_color=BORDER_COLOR)
        card_s.grid(row=0, column=1, sticky="nsew", padx=(8, 0))
        card_s.grid_columnconfigure(0, weight=1)
        card_s.grid_rowconfigure(1, weight=1)

        top_s = ctk.CTkFrame(card_s, fg_color="transparent")
        top_s.grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 10))
        top_s.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            top_s,
            text="🟠 VOIE SORTIE — Détecteur Départ",
            font=ctk.CTkFont(size=15, weight="bold"),
            text_color=ACCENT_AMBER,
        ).grid(row=0, column=0, sticky="w")

        ctk.CTkButton(top_s, text="Ouvrir", width=70, height=30, corner_radius=8, command=self.ouvrir_camera_sortie).grid(row=0, column=1, padx=3)
        ctk.CTkButton(top_s, text="Stop", width=60, height=30, corner_radius=8, fg_color=ACCENT_RED, hover_color="#DC2626", command=self.arreter_camera_sortie).grid(row=0, column=2, padx=3)
        ctk.CTkButton(top_s, text="Lire OCR", width=80, height=30, corner_radius=8, fg_color=ACCENT_BLUE, hover_color="#2563EB", command=self.lire_ocr_sortie).grid(row=0, column=3, padx=(3, 0))

        self.lbl_video_sortie = ctk.CTkLabel(
            card_s,
            text="Caméra SORTIE en attente\nCliquez sur « Ouvrir » pour démarrer",
            corner_radius=12,
            fg_color=BG_MAIN,
            text_color=TEXT_MUTED,
            font=ctk.CTkFont(size=13),
        )
        self.lbl_video_sortie.grid(row=1, column=0, sticky="nsew", padx=16, pady=(0, 12))

        form_s = ctk.CTkFrame(card_s, fg_color=BG_SUBCARD, corner_radius=12)
        form_s.grid(row=2, column=0, sticky="ew", padx=16, pady=(0, 16))
        form_s.grid_columnconfigure(1, weight=1)

        self.lbl_roi_sortie = ctk.CTkLabel(
            form_s,
            text="Plaque\nSortie",
            width=130,
            height=56,
            corner_radius=8,
            fg_color=BG_MAIN,
            text_color=TEXT_MUTED,
            font=ctk.CTkFont(size=11),
        )
        self.lbl_roi_sortie.grid(row=0, column=0, padx=12, pady=12)

        entry_s = ctk.CTkEntry(
            form_s,
            textvariable=self.plaque_sortie_var,
            placeholder_text="Ex : 183 تونس 4567",
            height=42,
            corner_radius=10,
            font=ctk.CTkFont(size=14, weight="bold"),
        )
        entry_s.grid(row=0, column=1, sticky="ew", padx=(0, 10), pady=12)
        entry_s.bind("<Return>", lambda _e: self.action_sortie())

        ctk.CTkButton(
            form_s,
            text="✓ Valider Sortie",
            height=42,
            width=145,
            corner_radius=10,
            fg_color=ACCENT_AMBER,
            hover_color="#D97706",
            text_color="#0B1120",
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self.action_sortie,
        ).grid(row=0, column=2, padx=(0, 12), pady=12)

        return frame

    def _construire_vue_historique(self, parent):
        frame = ctk.CTkFrame(parent, fg_color=BG_CARD, corner_radius=16, border_width=1, border_color=BORDER_COLOR)
        frame.grid_columnconfigure(0, weight=1)
        frame.grid_rowconfigure(1, weight=1)

        toolbar = ctk.CTkFrame(frame, fg_color="transparent")
        toolbar.grid(row=0, column=0, sticky="ew", padx=18, pady=(16, 12))
        toolbar.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            toolbar,
            text="Historique des Pointages (Double-cliquez sur une ligne EN_COURS pour préparer la sortie)",
            font=ctk.CTkFont(size=14, weight="bold"),
            text_color=TEXT_PRIMARY,
        ).grid(row=0, column=0, sticky="w")

        filter_seg = ctk.CTkSegmentedButton(
            toolbar,
            values=["Tous", "En cours", "Terminés"],
            variable=self.filtre_statut_var,
            command=lambda _v: self.actualiser_donnees(),
            height=34,
            corner_radius=8,
        )
        filter_seg.grid(row=0, column=1, padx=(0, 10))

        search = ctk.CTkEntry(
            toolbar,
            textvariable=self.recherche_var,
            placeholder_text="🔍 Rechercher une plaque...",
            width=220,
            height=34,
            corner_radius=8,
        )
        search.grid(row=0, column=2, padx=(0, 8))
        search.bind("<KeyRelease>", lambda _e: self.actualiser_donnees())

        ctk.CTkButton(
            toolbar,
            text="🔄 Actualiser",
            height=34,
            width=110,
            corner_radius=8,
            command=self.actualiser_donnees,
        ).grid(row=0, column=3)

        table_wrap = ctk.CTkFrame(frame, fg_color="transparent")
        table_wrap.grid(row=1, column=0, sticky="nsew", padx=18, pady=(0, 18))
        table_wrap.grid_columnconfigure(0, weight=1)
        table_wrap.grid_rowconfigure(0, weight=1)

        colonnes = ("id", "plaque", "entree", "sortie", "duree", "statut")
        self.tree = ttk.Treeview(table_wrap, columns=colonnes, show="headings", style="Modern.Treeview")

        titres = {
            "id": "ID",
            "plaque": "Immatriculation",
            "entree": "Heure d'Entrée",
            "sortie": "Heure de Sortie",
            "duree": "Durée",
            "statut": "Statut",
        }
        largeurs = {"id": 70, "plaque": 220, "entree": 220, "sortie": 220, "duree": 140, "statut": 150}

        for col in colonnes:
            self.tree.heading(col, text=titres[col])
            self.tree.column(col, width=largeurs[col], anchor="center")

        self.tree.tag_configure("en_cours", foreground="#FBBF24")
        self.tree.tag_configure("termine", foreground="#34D399")
        self.tree.bind("<Double-1>", self._selectionner_ligne_pour_sortie)

        scroll = ttk.Scrollbar(table_wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")

        return frame

    def _changer_vue(self, valeur):
        if valeur == "🎥 Caméras & Détection":
            self.vue_historique.grid_forget()
            self.vue_cameras.grid(row=0, column=0, sticky="nsew")
        else:
            self.vue_cameras.grid_forget()
            self.vue_historique.grid(row=0, column=0, sticky="nsew")
            self.actualiser_donnees()

    def _selectionner_ligne_pour_sortie(self, _event):
        sel = self.tree.selection()
        if not sel:
            return
        vals = self.tree.item(sel[0], "values")
        if len(vals) >= 6 and vals[5] == "EN_COURS":
            self.plaque_sortie_var.set(vals[1])
            self.nav_tabs.set("🎥 Caméras & Détection")
            self._changer_vue("🎥 Caméras & Détection")
            self.status_var.set(f"● Plaque {vals[1]} prête pour validation de sortie")

    # ==========================================
    # GESTION CAMÉRAS ENTRÉE & SORTIE
    # ==========================================
    def _ouvrir_flux(self, index_exclus=None):
        allow_same = self.same_cam_var.get()
        for backend in (cv2.CAP_DSHOW, cv2.CAP_ANY):
            for idx in (0, 1, 2, 3):
                if not allow_same and index_exclus is not None and idx == index_exclus:
                    continue
                cap = cv2.VideoCapture(idx, backend)
                if cap.isOpened():
                    ret, frame = cap.read()
                    if ret and frame is not None and frame.size > 0:
                        return cap, idx
                cap.release()
        return None, None

    def ouvrir_camera_entree(self):
        if self.active_entree:
            return
        cap, idx = self._ouvrir_flux(index_exclus=self.idx_sortie)
        if cap is None:
            messagebox.showwarning(
                "Caméra Entrée",
                "Impossible d'ouvrir la caméra ENTRÉE.\n"
                "Si vous testez avec 1 seule webcam, cochez « Mode test 1 seule webcam » en bas à droite.",
            )
            return
        self.cap_entree = cap
        self.idx_entree = idx
        self.active_entree = True
        self._maj_statut_cameras()
        self._boucle_entree()

    def arreter_camera_entree(self):
        self.active_entree = False
        if self.cap_entree is not None:
            self.cap_entree.release()
            self.cap_entree = None
        self.idx_entree = None
        self.lbl_video_entree.configure(image=None, text="Caméra ENTRÉE arrêtée")
        self._maj_statut_cameras()

    def ouvrir_camera_sortie(self):
        if self.active_sortie:
            return
        cap, idx = self._ouvrir_flux(index_exclus=self.idx_entree)
        if cap is None:
            messagebox.showwarning(
                "Caméra Sortie",
                "Aucune deuxième caméra détectée pour la SORTIE.\n"
                "Si vous testez avec 1 seule webcam, cochez « Mode test 1 seule webcam » en bas à droite.",
            )
            return
        self.cap_sortie = cap
        self.idx_sortie = idx
        self.active_sortie = True
        self._maj_statut_cameras()
        self._boucle_sortie()

    def arreter_camera_sortie(self):
        self.active_sortie = False
        if self.cap_sortie is not None:
            self.cap_sortie.release()
            self.cap_sortie = None
        self.idx_sortie = None
        self.lbl_video_sortie.configure(image=None, text="Caméra SORTIE arrêtée")
        self._maj_statut_cameras()

    def ouvrir_deux_cameras(self):
        self.ouvrir_camera_entree()
        self.ouvrir_camera_sortie()

    def arreter_deux_cameras(self):
        self.arreter_camera_entree()
        self.arreter_camera_sortie()

    def _maj_statut_cameras(self):
        e = f"Entrée: Cam #{self.idx_entree}" if self.active_entree else "Entrée: OFF"
        s = f"Sortie: Cam #{self.idx_sortie}" if self.active_sortie else "Sortie: OFF"
        self.status_var.set(f"● {e}  |  {s}")

    def _boucle_entree(self):
        if not self.active_entree or self.cap_entree is None:
            return
        ret, frame = self.cap_entree.read()
        if ret and frame is not None and frame.size > 0:
            self.last_frame_entree = frame
            annotee, roi, _ = analyser_frame(frame, voie="ENTREE")

            rgb = cv2.cvtColor(annotee, cv2.COLOR_BGR2RGB)
            img = ctk.CTkImage(light_image=Image.fromarray(rgb), dark_image=Image.fromarray(rgb), size=(560, 320))
            self.lbl_video_entree._img = img
            self.lbl_video_entree.configure(image=img, text="")

            if roi is not None and roi.size > 0:
                roi_rgb = cv2.cvtColor(roi, cv2.COLOR_BGR2RGB)
                roi_img = ctk.CTkImage(light_image=Image.fromarray(roi_rgb), dark_image=Image.fromarray(roi_rgb), size=(130, 56))
                self.lbl_roi_entree._roi = roi_img
                self.lbl_roi_entree.configure(image=roi_img, text="")

        if self.active_entree:
            self.after(30, self._boucle_entree)

    def _boucle_sortie(self):
        if not self.active_sortie or self.cap_sortie is None:
            return
        ret, frame = self.cap_sortie.read()
        if ret and frame is not None and frame.size > 0:
            self.last_frame_sortie = frame
            annotee, roi, _ = analyser_frame(frame, voie="SORTIE")

            rgb = cv2.cvtColor(annotee, cv2.COLOR_BGR2RGB)
            img = ctk.CTkImage(light_image=Image.fromarray(rgb), dark_image=Image.fromarray(rgb), size=(560, 320))
            self.lbl_video_sortie._img = img
            self.lbl_video_sortie.configure(image=img, text="")

            if roi is not None and roi.size > 0:
                roi_rgb = cv2.cvtColor(roi, cv2.COLOR_BGR2RGB)
                roi_img = ctk.CTkImage(light_image=Image.fromarray(roi_rgb), dark_image=Image.fromarray(roi_rgb), size=(130, 56))
                self.lbl_roi_sortie._roi = roi_img
                self.lbl_roi_sortie.configure(image=roi_img, text="")

        if self.active_sortie:
            self.after(30, self._boucle_sortie)

    def lire_ocr_entree(self):
        if self.last_frame_entree is None:
            messagebox.showwarning("OCR Entrée", "Ouvrez d'abord la caméra ENTRÉE.")
            return
        _, _, plaque = analyser_frame(self.last_frame_entree, voie="ENTREE")
        if plaque:
            self.plaque_entree_var.set(plaque)
        else:
            messagebox.showinfo("OCR Entrée", "Aucune plaque détectée automatiquement. Saisissez-la manuellement ou branchez EasyOCR.")

    def lire_ocr_sortie(self):
        if self.last_frame_sortie is None:
            messagebox.showwarning("OCR Sortie", "Ouvrez d'abord la caméra SORTIE.")
            return
        _, _, plaque = analyser_frame(self.last_frame_sortie, voie="SORTIE")
        if plaque:
            self.plaque_sortie_var.set(plaque)
        else:
            messagebox.showinfo("OCR Sortie", "Aucune plaque détectée automatiquement. Saisissez-la manuellement ou branchez EasyOCR.")

    def action_entree(self):
        ok, msg = enregistrer_entree(self.plaque_entree_var.get())
        if ok:
            self.status_var.set(f"● {msg}")
            self.plaque_entree_var.set("")
            messagebox.showinfo("Entrée Validée", msg)
        else:
            messagebox.showwarning("Attention", msg)
        self.actualiser_donnees()

    def action_sortie(self):
        ok, msg = enregistrer_sortie(self.plaque_sortie_var.get())
        if ok:
            self.status_var.set(f"● {msg}")
            self.plaque_sortie_var.set("")
            messagebox.showinfo("Sortie Validée", msg)
        else:
            messagebox.showwarning("Attention", msg)
        self.actualiser_donnees()

    def actualiser_donnees(self):
        try:
            presents = compter_vehicules_presents()
            sorties_auj = compter_sorties_aujourdhui()
            libres = max(0, CAPACITE_PARKING - presents)
            taux = int(round((presents / CAPACITE_PARKING) * 100)) if CAPACITE_PARKING > 0 else 0

            self.kpi_presents_var.set(f"{presents} / {CAPACITE_PARKING}")
            self.kpi_libres_var.set(str(libres))
            self.kpi_sorties_var.set(str(sorties_auj))
            self.kpi_taux_var.set(f"{taux}%")

            for item in self.tree.get_children():
                self.tree.delete(item)

            rows = charger_historique(self.recherche_var.get(), self.filtre_statut_var.get())
            for id_p, plaque, d_entree, d_sortie, duree, statut in rows:
                entree_str = d_entree.strftime("%d/%m/%Y %H:%M:%S") if d_entree else "-"
                sortie_str = d_sortie.strftime("%d/%m/%Y %H:%M:%S") if d_sortie else "-"
                duree_str = f"{duree} min" if duree is not None else "En cours"
                tag = "en_cours" if statut == "EN_COURS" else "termine"
                self.tree.insert("", "end", values=(id_p, plaque, entree_str, sortie_str, duree_str, statut), tags=(tag,))
        except Error as e:
            self.status_var.set("● Erreur de connexion MySQL")
            messagebox.showerror("Erreur MySQL", f"Impossible de joindre la base :\n{e}")

    def on_close(self):
        self.arreter_deux_cameras()
        self.destroy()


if __name__ == "__main__":
    app = SmartParkingUI()
    app.protocol("WM_DELETE_WINDOW", app.on_close)
    app.mainloop()