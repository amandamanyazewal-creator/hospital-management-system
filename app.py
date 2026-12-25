import io
import base64
from datetime import datetime, timedelta
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from flask import Flask, render_template, request, redirect, url_for, flash, session
from functools import wraps
from werkzeug.security import check_password_hash, generate_password_hash
import pyodbc

app = Flask(__name__)
app.secret_key = "change-this-secret"

def get_connection():
    conn_str = (
    "DRIVER={ODBC Driver 18 for SQL Server};"
    "SERVER=DESKTOP-2F8QL7R\\SQLEXPRESS;"
    "DATABASE=HospitalDB;"
    "Trusted_Connection=yes;"
    "TrustServerCertificate=yes;"
    )
    return pyodbc.connect(conn_str)
# which roles can open which pages
ROLE_PAGES = {
    "Admin":      ["admin","register", "vitals","cashier", "lab", "pharmacy"],
    "CEO":        [ "report"],
    "Doctor":     ["doctor", "consult"],
    "Nurse":      ["vitals"],
    "Reception":  ["register"],
    "Cashier":    ["cashier"],
    "Lab":        ["lab"],
    "Pharmacist": ["pharmacy"],
}

def login_required(page):
    def decorator(f):
        @wraps(f)
        def wrapper(*args, **kwargs):
            if "role" not in session:
                return redirect(url_for("login"))
            if page not in ROLE_PAGES.get(session["role"], []):
                flash("You do not have permission to open this page.", "error")
                return redirect(url_for("home"))
            return f(*args, **kwargs)
        return wrapper
    return decorator

@app.context_processor
def inject_user():
    role = session.get("role")
    return {
        "current_user": session.get("full_name"),
        "current_role": role,
        "allowed_pages": ROLE_PAGES.get(role, []),
    }

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form["username"].strip()
        password = request.form["password"]

        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT UserID, PasswordHash, FullName, Role FROM Users WHERE Username = ?",
            (username,),
        )
        user = cursor.fetchone()
        conn.close()

        if user and check_password_hash(user.PasswordHash, password):
            session["user_id"] = user.UserID
            session["full_name"] = user.FullName
            session["role"] = user.Role
            return redirect(url_for("home"))

        flash("Wrong username or password.", "error")
        return redirect(url_for("login"))
    return render_template("login.html")

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))

@app.route("/")
def home():
    if "role" not in session:
        return redirect(url_for("login"))
    return render_template("home.html")

@app.route("/register", methods=["GET", "POST"])
@login_required("register")
def register():
    if request.method == "POST":
        card_number = request.form["card_number"].strip()
        first_name = request.form["first_name"].strip()
        last_name = request.form["last_name"].strip()
        gender = request.form["gender"]
        date_of_birth = request.form["date_of_birth"]
        phone = request.form["phone"].strip()
        address = request.form["address"].strip()

        try:
            conn = get_connection()
            cursor = conn.cursor()
            cursor.execute(
                """INSERT INTO Patients
                   (CardNumber, FirstName, LastName, Gender, DateOfBirth, Phone, Address)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (card_number, first_name, last_name, gender, date_of_birth, phone, address),
            )
            conn.commit()
            conn.close()
            flash("Patient registered. Send the patient to the cashier to pay the card fee.", "success")
        except pyodbc.IntegrityError:
            flash("This card number already exists.", "error")
        except Exception as e:
            flash(f"Error: {e}", "error")

        return redirect(url_for("register"))

    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT TOP 10 CardNumber, FirstName, LastName, Gender, Phone FROM Patients ORDER BY PatientID DESC"
    )
    patients = cursor.fetchall()
    conn.close()
    return render_template("register.html", patients=patients)

@app.route("/vitals", methods=["GET", "POST"])
@login_required("vitals")
def vitals():
    patient = None
    card_number = request.args.get("card_number", "").strip()

    if request.method == "POST":
        patient_id = request.form["patient_id"]
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT CardFeeStatus FROM Patients WHERE PatientID = ?", (patient_id,))
        row = cursor.fetchone()
        conn.close()
        if row is None or row[0] != "Paid":
            flash("The card fee is not paid. Send the patient to the cashier.", "error")
            return redirect(url_for("vitals"))
        temperature = request.form["temperature"] or None
        blood_pressure = request.form["blood_pressure"].strip()
        pulse_rate = request.form["pulse_rate"] or None
        respiratory_rate = request.form["respiratory_rate"] or None
        weight = request.form["weight"] or None
        height = request.form["height"] or None

        try:
            conn = get_connection()
            cursor = conn.cursor()

            # open a new visit for this patient
            cursor.execute(
                "INSERT INTO Visits (PatientID, Status) OUTPUT INSERTED.VisitID VALUES (?, 'VitalsTaken')",
                (patient_id,),
            )
            visit_id = cursor.fetchone()[0]

            # save the vital signs for that visit
            cursor.execute(
                """INSERT INTO VitalSigns
                   (VisitID, Temperature, BloodPressure, PulseRate, RespiratoryRate, Weight, Height)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (visit_id, temperature, blood_pressure, pulse_rate, respiratory_rate, weight, height),
            )
            conn.commit()
            conn.close()
            flash(f"Vital signs saved. Visit number: {visit_id}", "success")
        except Exception as e:
            flash(f"Error: {e}", "error")

        return redirect(url_for("vitals"))

    if card_number:
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute(
                        "SELECT PatientID, CardNumber, FirstName, LastName, Gender, DateOfBirth, CardFeeStatus FROM Patients WHERE CardNumber = ?",
            (card_number,),
        )
        patient = cursor.fetchone()
        conn.close()
        if patient is None:
            flash("No patient found with this card number.", "error")

    return render_template("vitals.html", patient=patient, card_number=card_number)

@app.route("/doctor")
@login_required("doctor")
def doctor():
    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute("SELECT DoctorID, FullName FROM Doctors ORDER BY FullName")
    doctors = cursor.fetchall()

    # patients whose vital signs are taken and who wait for the doctor
    cursor.execute(
        """SELECT v.VisitID, v.VisitDate, v.Status, p.CardNumber, p.FirstName, p.LastName
           FROM Visits v
           JOIN Patients p ON p.PatientID = v.PatientID
            WHERE v.Status IN ('VitalsTaken', 'WithDoctor', 'WaitingPayment')
           ORDER BY v.VisitDate"""
    )
    waiting = cursor.fetchall()
    conn.close()
    return render_template("doctor.html", doctors=doctors, waiting=waiting)


@app.route("/consult/<int:visit_id>", methods=["GET", "POST"])
@login_required("consult")
def consult(visit_id):
    conn = get_connection()
    cursor = conn.cursor()

    if request.method == "POST":
        action = request.form["action"]

        if action == "note":
            doctor_id = request.form["doctor_id"]
            chief_complaint = request.form["chief_complaint"].strip()
            diagnosis = request.form["diagnosis"].strip()
            note_text = request.form["note_text"].strip()
            cursor.execute(
                """INSERT INTO ClinicalNotes (VisitID, DoctorID, ChiefComplaint, Diagnosis, NoteText)
                   VALUES (?, ?, ?, ?, ?)""",
                (visit_id, doctor_id, chief_complaint, diagnosis, note_text),
            )
            cursor.execute(
                "UPDATE Visits SET DoctorID = ?, Status = 'WithDoctor' WHERE VisitID = ?",
                (doctor_id, visit_id),
            )
            flash("Clinical note saved.", "success")

        elif action == "investigation":
            service_id = request.form["service_id"]
            cursor.execute(
                "INSERT INTO Investigations (VisitID, ServiceID) VALUES (?, ?)",
                (visit_id, service_id),
            )
            cursor.execute(
                "UPDATE Visits SET Status = 'WaitingPayment' WHERE VisitID = ?",
                (visit_id,),
            )
            flash("Order sent. The patient must pay at the cashier.", "success")
        elif action == "finish":
            cursor.execute(
                "UPDATE Visits SET Status = 'Completed' WHERE VisitID = ?",
                (visit_id,),
            )
            conn.commit()
            conn.close()
            flash("Visit completed.", "success")
            return redirect(url_for("doctor"))

        elif action == "prescription":
            medicine_id = request.form["medicine_id"]
            dosage = request.form["dosage"].strip()
            frequency = request.form["frequency"].strip()
            duration = request.form["duration"].strip()
            quantity = request.form.get("quantity") or 1
            cursor.execute(
                """INSERT INTO Prescriptions (VisitID, MedicineID, Dosage, Frequency, Duration, Quantity)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (visit_id, medicine_id, dosage, frequency, duration, quantity),
            )
            flash("Prescription saved. The patient must pay at the cashier.", "success")

        conn.commit()
        conn.close()
        return redirect(url_for("consult", visit_id=visit_id))

    cursor.execute(
        """SELECT v.VisitID, v.VisitDate, v.Status, p.CardNumber, p.FirstName, p.LastName,
                  p.Gender, p.DateOfBirth
           FROM Visits v JOIN Patients p ON p.PatientID = v.PatientID
           WHERE v.VisitID = ?""",
        (visit_id,),
    )
    visit = cursor.fetchone()

    cursor.execute(
        """SELECT Temperature, BloodPressure, PulseRate, RespiratoryRate, Weight, Height
           FROM VitalSigns WHERE VisitID = ?""",
        (visit_id,),
    )
    vitals = cursor.fetchone()

    cursor.execute("SELECT DoctorID, FullName FROM Doctors ORDER BY FullName")
    doctors = cursor.fetchall()

    cursor.execute(
        """SELECT n.ChiefComplaint, n.Diagnosis, n.NoteText, n.CreatedAt, d.FullName
           FROM ClinicalNotes n JOIN Doctors d ON d.DoctorID = n.DoctorID
           WHERE n.VisitID = ? ORDER BY n.CreatedAt DESC""",
        (visit_id,),
    )
    notes = cursor.fetchall()

    # lab tests and procedures from the price list
    cursor.execute(
        "SELECT ServiceID, ServiceName, ServiceType, Price FROM Services WHERE ServiceType IN ('Lab', 'Procedure') ORDER BY ServiceType, ServiceName"
    )
    services = cursor.fetchall()

    # orders already made for this visit
    cursor.execute(
        """SELECT s.ServiceName, s.ServiceType, s.Price, i.PaymentStatus, i.Result
           FROM Investigations i JOIN Services s ON s.ServiceID = i.ServiceID
           WHERE i.VisitID = ? ORDER BY i.OrderedAt""",
        (visit_id,),
    )
    investigations = cursor.fetchall()

    cursor.execute("SELECT MedicineID, MedicineName, Strength, Form FROM Medicines ORDER BY MedicineName")
    medicines = cursor.fetchall()

    cursor.execute(
        """SELECT m.MedicineName, m.Strength, pr.Dosage, pr.Frequency, pr.Duration,
                  pr.Quantity, pr.PaymentStatus, pr.DispensedAt
           FROM Prescriptions pr JOIN Medicines m ON m.MedicineID = pr.MedicineID
           WHERE pr.VisitID = ? ORDER BY pr.PrescribedAt""",
        (visit_id,),
    )
    prescriptions = cursor.fetchall()
    conn.close()

    return render_template(
        "consult.html",
        visit=visit,
        vitals=vitals,
        doctors=doctors,
        notes=notes,
        services=services,
        investigations=investigations,
        medicines=medicines,
        prescriptions=prescriptions,
    )
    
    
@app.route("/cashier", methods=["GET", "POST"])
@login_required("cashier")
def cashier():
    card_number = request.args.get("card_number", "").strip()

    if request.method == "POST":
        card_number = request.form["card_number"]
        investigation_id = request.form.get("investigation_id")
        prescription_id = request.form.get("prescription_id")
        card_fee_patient = request.form.get("card_fee_patient")
        conn = None

        try:
            conn = get_connection()
            cursor = conn.cursor()

            if card_fee_patient:
                # payment for the card fee
                cursor.execute(
                    "SELECT Price FROM Services WHERE ServiceType = 'Card'"
                )
                fee = cursor.fetchone()[0]
                cursor.execute(
                    "SELECT CardFeeStatus FROM Patients WHERE PatientID = ?",
                    (card_fee_patient,),
                )
                status = cursor.fetchone()
                if status is None or status[0] == "Paid":
                    flash("The card fee is already paid.", "error")
                else:
                    cursor.execute(
                        """INSERT INTO Payments (PatientID, Amount, PaymentType)
                           VALUES (?, ?, 'Card')""",
                        (card_fee_patient, fee),
                    )
                    cursor.execute(
                        "UPDATE Patients SET CardFeeStatus = 'Paid' WHERE PatientID = ?",
                        (card_fee_patient,),
                    )
                    conn.commit()
                    flash(f"Card fee of {fee} birr received.", "success")

            elif prescription_id:
                # payment for a medicine
                cursor.execute(
                    """SELECT pr.VisitID, pr.Quantity * m.UnitPrice
                       FROM Prescriptions pr JOIN Medicines m ON m.MedicineID = pr.MedicineID
                       WHERE pr.PrescriptionID = ? AND pr.PaymentStatus = 'Unpaid'""",
                    (prescription_id,),
                )
                row = cursor.fetchone()

                if row is None:
                    flash("This medicine is already paid or does not exist.", "error")
                else:
                    visit_id, amount = row
                    cursor.execute(
                        """INSERT INTO Payments (VisitID, PrescriptionID, Amount, PaymentType)
                           VALUES (?, ?, ?, 'Medicine')""",
                        (visit_id, prescription_id, amount),
                    )
                    cursor.execute(
                        "UPDATE Prescriptions SET PaymentStatus = 'Paid' WHERE PrescriptionID = ?",
                        (prescription_id,),
                    )
                    conn.commit()
                    flash(f"Payment of {amount} birr received.", "success")

            else:
                # payment for a lab test or procedure
                cursor.execute(
                    """SELECT i.VisitID, s.ServiceType, s.Price
                       FROM Investigations i JOIN Services s ON s.ServiceID = i.ServiceID
                       WHERE i.InvestigationID = ? AND i.PaymentStatus = 'Unpaid'""",
                    (investigation_id,),
                )
                row = cursor.fetchone()

                if row is None:
                    flash("This order is already paid or does not exist.", "error")
                else:
                    visit_id, service_type, price = row
                    cursor.execute(
                        """INSERT INTO Payments (VisitID, InvestigationID, Amount, PaymentType)
                           VALUES (?, ?, ?, ?)""",
                        (visit_id, investigation_id, price, service_type),
                    )
                    cursor.execute(
                        "UPDATE Investigations SET PaymentStatus = 'Paid' WHERE InvestigationID = ?",
                        (investigation_id,),
                    )

                    # if no order is unpaid, the patient goes back to the doctor
                    cursor.execute(
                        "SELECT COUNT(*) FROM Investigations WHERE VisitID = ? AND PaymentStatus = 'Unpaid'",
                        (visit_id,),
                    )
                    if cursor.fetchone()[0] == 0:
                        cursor.execute(
                            "UPDATE Visits SET Status = 'WithDoctor' WHERE VisitID = ?",
                            (visit_id,),
                        )
                    conn.commit()
                    flash(f"Payment of {price} birr received.", "success")

        except Exception as e:
            flash(f"Error: {e}", "error")
        finally:
            if conn:
                conn.close()

        return redirect(url_for("cashier", card_number=card_number))

    patient = None
    unpaid = []
    medicines = []
    paid = []

    if card_number:
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute(
                        "SELECT PatientID, CardNumber, FirstName, LastName, CardFeeStatus FROM Patients WHERE CardNumber = ?",
            (card_number,),
        )
        patient = cursor.fetchone()

        if patient is None:
            flash("No patient found with this card number.", "error")
        else:
            cursor.execute(
                """SELECT i.InvestigationID, i.VisitID, s.ServiceName, s.ServiceType, s.Price
                   FROM Investigations i
                   JOIN Services s ON s.ServiceID = i.ServiceID
                   JOIN Visits v ON v.VisitID = i.VisitID
                   WHERE v.PatientID = ? AND i.PaymentStatus = 'Unpaid'
                   ORDER BY i.OrderedAt""",
                (patient.PatientID,),
            )
            unpaid = cursor.fetchall()

            cursor.execute(
                """SELECT pr.PrescriptionID, pr.VisitID, m.MedicineName, m.Strength,
                          pr.Quantity, m.UnitPrice, pr.Quantity * m.UnitPrice AS Total
                   FROM Prescriptions pr
                   JOIN Medicines m ON m.MedicineID = pr.MedicineID
                   JOIN Visits v ON v.VisitID = pr.VisitID
                   WHERE v.PatientID = ? AND pr.PaymentStatus = 'Unpaid'
                   ORDER BY pr.PrescribedAt""",
                (patient.PatientID,),
            )
            medicines = cursor.fetchall()

            cursor.execute(
                """SELECT pay.PaymentID, pay.VisitID, pay.Amount, pay.PaymentType, pay.PaidAt
                   FROM Payments pay
                   LEFT JOIN Visits v ON v.VisitID = pay.VisitID
                   WHERE v.PatientID = ? OR pay.PatientID = ?
                   ORDER BY pay.PaidAt DESC""",
                (patient.PatientID, patient.PatientID),
            )
            paid = cursor.fetchall()
        conn.close()

    total_unpaid = sum(u.Price for u in unpaid) + sum(m.Total for m in medicines)
    return render_template(
        "cashier.html",
        patient=patient,
        card_number=card_number,
        unpaid=unpaid,
        medicines=medicines,
        paid=paid,
        total_unpaid=total_unpaid,
    ) 
    
@app.route("/lab", methods=["GET", "POST"])
@login_required("lab")
def lab():
    if request.method == "POST":
        investigation_id = request.form["investigation_id"]
        result = request.form["result"].strip()

        try:
            conn = get_connection()
            cursor = conn.cursor()
            cursor.execute(
                """UPDATE Investigations
                   SET Result = ?, ResultAt = GETDATE()
                   WHERE InvestigationID = ? AND PaymentStatus = 'Paid'""",
                (result, investigation_id),
            )
            conn.commit()
            conn.close()
            flash("Result saved.", "success")
        except Exception as e:
            flash(f"Error: {e}", "error")

        return redirect(url_for("lab"))

    conn = get_connection()
    cursor = conn.cursor()

    # paid lab orders with no result yet
    cursor.execute(
        """SELECT i.InvestigationID, i.VisitID, i.OrderedAt, s.ServiceName,
                  p.CardNumber, p.FirstName, p.LastName
           FROM Investigations i
           JOIN Services s ON s.ServiceID = i.ServiceID
           JOIN Visits v ON v.VisitID = i.VisitID
           JOIN Patients p ON p.PatientID = v.PatientID
           WHERE s.ServiceType = 'Lab' AND i.PaymentStatus = 'Paid' AND i.Result IS NULL
           ORDER BY i.OrderedAt"""
    )
    pending = cursor.fetchall()

    # the last 10 finished results
    cursor.execute(
        """SELECT TOP 10 i.VisitID, s.ServiceName, p.CardNumber, p.FirstName, p.LastName,
                  i.Result, i.ResultAt
           FROM Investigations i
           JOIN Services s ON s.ServiceID = i.ServiceID
           JOIN Visits v ON v.VisitID = i.VisitID
           JOIN Patients p ON p.PatientID = v.PatientID
           WHERE s.ServiceType = 'Lab' AND i.Result IS NOT NULL
           ORDER BY i.ResultAt DESC"""
    )
    done = cursor.fetchall()
    conn.close()
    return render_template("lab.html", pending=pending, done=done)

@app.route("/pharmacy", methods=["GET", "POST"])
@login_required("pharmacy")
def pharmacy():
    if request.method == "POST":
        prescription_id = request.form["prescription_id"]
        try:
            conn = get_connection()
            cursor = conn.cursor()
            cursor.execute(
                """UPDATE Prescriptions SET DispensedAt = GETDATE()
                   WHERE PrescriptionID = ? AND PaymentStatus = 'Paid' AND DispensedAt IS NULL""",
                (prescription_id,),
            )
            conn.commit()
            conn.close()
            flash("Medicine dispensed.", "success")
        except Exception as e:
            flash(f"Error: {e}", "error")
        return redirect(url_for("pharmacy"))

    conn = get_connection()
    cursor = conn.cursor()

    # paid prescriptions that are not given yet
    cursor.execute(
        """SELECT pr.PrescriptionID, pr.VisitID, m.MedicineName, m.Strength, m.Form,
                  pr.Dosage, pr.Frequency, pr.Duration, pr.Quantity,
                  p.CardNumber, p.FirstName, p.LastName
           FROM Prescriptions pr
           JOIN Medicines m ON m.MedicineID = pr.MedicineID
           JOIN Visits v ON v.VisitID = pr.VisitID
           JOIN Patients p ON p.PatientID = v.PatientID
           WHERE pr.PaymentStatus = 'Paid' AND pr.DispensedAt IS NULL
           ORDER BY pr.PrescribedAt"""
    )
    pending = cursor.fetchall()

    # the last 10 given medicines
    cursor.execute(
        """SELECT TOP 10 pr.VisitID, m.MedicineName, pr.Quantity,
                  p.CardNumber, p.FirstName, p.LastName, pr.DispensedAt
           FROM Prescriptions pr
           JOIN Medicines m ON m.MedicineID = pr.MedicineID
           JOIN Visits v ON v.VisitID = pr.VisitID
           JOIN Patients p ON p.PatientID = v.PatientID
           WHERE pr.DispensedAt IS NOT NULL
           ORDER BY pr.DispensedAt DESC"""
    )
    done = cursor.fetchall()
    conn.close()
    return render_template("pharmacy.html", pending=pending, done=done)
VALID_ROLES = ["Admin", "CEO", "Doctor", "Nurse", "Reception", "Cashier", "Lab", "Pharmacist"]

@app.route("/admin", methods=["GET", "POST"])
@login_required("admin")
def admin():
    if request.method == "POST":
        action = request.form["action"]
        conn = None
        try:
            conn = get_connection()
            cursor = conn.cursor()

            if action == "create":
                username = request.form["username"].strip()
                full_name = request.form["full_name"].strip()
                password = request.form["password"]
                role = request.form["role"]

                if role not in VALID_ROLES:
                    flash("Invalid role.", "error")
                elif len(password) < 6:
                    flash("Password must be at least 6 characters.", "error")
                else:
                    cursor.execute("SELECT COUNT(*) FROM Users WHERE Username = ?", (username,))
                    if cursor.fetchone()[0] > 0:
                        flash("This username already exists.", "error")
                    else:
                        cursor.execute(
                            "INSERT INTO Users (Username, PasswordHash, FullName, Role) VALUES (?, ?, ?, ?)",
                            (username, generate_password_hash(password), full_name, role),
                        )
                        conn.commit()
                        flash(f"User {username} created.", "success")

            elif action == "reset":
                user_id = request.form["user_id"]
                password = request.form["password"]
                if len(password) < 6:
                    flash("Password must be at least 6 characters.", "error")
                else:
                    cursor.execute(
                        "UPDATE Users SET PasswordHash = ? WHERE UserID = ?",
                        (generate_password_hash(password), user_id),
                    )
                    conn.commit()
                    flash("Password changed.", "success")

            elif action == "delete":
                user_id = request.form["user_id"]
                if str(user_id) == str(session.get("user_id")):
                    flash("You cannot delete your own account.", "error")
                else:
                    cursor.execute("DELETE FROM Users WHERE UserID = ?", (user_id,))
                    conn.commit()
                    flash("User deleted.", "success")

        except Exception as e:
            flash(f"Error: {e}", "error")
        finally:
            if conn:
                conn.close()

        return redirect(url_for("admin"))

    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT UserID, Username, FullName, Role FROM Users ORDER BY Role, Username")
    users = cursor.fetchall()
    conn.close()

    return render_template("admin.html", users=users, roles=VALID_ROLES)

CHART_COLORS = ["#0b5d8a", "#2a9d8f", "#e9c46a", "#f4a261", "#e76f51", "#8e6bbf", "#5c7a99", "#7cb518"]


def fig_to_base64(fig):
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=110, bbox_inches="tight")
    plt.close(fig)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def bar_chart(data, title, ylabel, horizontal=False):
    if not data:
        return None
    names = [str(d[0]) for d in data]
    values = [d[1] for d in data]
    colors = [CHART_COLORS[i % len(CHART_COLORS)] for i in range(len(data))]

    fig, ax = plt.subplots(figsize=(6.5, 3.6))
    if horizontal:
        bars = ax.barh(names, values, color=colors)
        ax.invert_yaxis()
        ax.set_xlabel(ylabel)
        for b, v in zip(bars, values):
            ax.text(b.get_width(), b.get_y() + b.get_height() / 2, " " + str(v), va="center", fontsize=9)
    else:
        bars = ax.bar(names, values, color=colors)
        ax.set_ylabel(ylabel)
        for b, v in zip(bars, values):
            ax.text(b.get_x() + b.get_width() / 2, b.get_height(), str(v), ha="center", va="bottom", fontsize=9)
        plt.setp(ax.get_xticklabels(), rotation=25, ha="right")
    ax.set_title(title, fontsize=12, color="#0b5d8a")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.grid(axis="y" if not horizontal else "x", alpha=0.25)
    return fig_to_base64(fig)


def line_chart(data, title, ylabel, color):
    if not data:
        return None
    days = [d[0] for d in data]
    values = [d[1] for d in data]

    fig, ax = plt.subplots(figsize=(6.5, 3.6))
    ax.plot(days, values, color=color, marker="o", linewidth=2)
    ax.fill_between(days, values, color=color, alpha=0.12)
    for x, v in zip(days, values):
        ax.annotate(str(v), (x, v), textcoords="offset points", xytext=(0, 7), ha="center", fontsize=8)
    ax.set_title(title, fontsize=12, color="#0b5d8a")
    ax.set_ylabel(ylabel)
    ax.set_ylim(bottom=0)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.grid(axis="y", alpha=0.25)
    # show at most 8 dates on the bottom so they do not overlap
    step = max(1, len(days) // 8)
    ax.set_xticks(days[::step])
    plt.setp(ax.get_xticklabels(), rotation=25, ha="right", fontsize=8)
    return fig_to_base64(fig)


def pie_chart(data, title):
    if not data:
        return None
    names = [str(d[0]) for d in data]
    values = [d[1] for d in data]
    fig, ax = plt.subplots(figsize=(6.5, 3.6))
    ax.pie(
        values,
        labels=names,
        colors=CHART_COLORS[: len(data)],
        autopct="%1.0f%%",
        startangle=90,
        wedgeprops={"width": 0.45, "edgecolor": "white"},
    )
    ax.set_title(title, fontsize=12, color="#0b5d8a")
    return fig_to_base64(fig)


@app.route("/report")
@login_required("report")
def report():
    period = request.args.get("period", "30")
    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)

    if period == "1":
        start = today
        period_label = "Today"
    elif period == "7":
        start = today - timedelta(days=6)
        period_label = "Last 7 days"
    elif period == "365":
        start = datetime(today.year, 1, 1)
        period_label = "This year"
    elif period == "all":
        start = datetime(2000, 1, 1)
        period_label = "All time"
    else:
        period = "30"
        start = today - timedelta(days=29)
        period_label = "Last 30 days"

    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute("SELECT COUNT(*) FROM Patients WHERE RegisteredAt >= ?", (start,))
    new_patients = cursor.fetchone()[0]

    cursor.execute("SELECT COUNT(*) FROM Visits WHERE VisitDate >= ?", (start,))
    total_visits = cursor.fetchone()[0]

    cursor.execute("SELECT ISNULL(SUM(Amount), 0) FROM Payments WHERE PaidAt >= ?", (start,))
    total_revenue = float(cursor.fetchone()[0])

    cursor.execute("SELECT COUNT(*) FROM Prescriptions WHERE DispensedAt >= ?", (start,))
    dispensed = cursor.fetchone()[0]

    cursor.execute(
        """SELECT CONVERT(varchar(10), VisitDate, 120) AS Day, COUNT(*) AS Total
           FROM Visits WHERE VisitDate >= ?
           GROUP BY CONVERT(varchar(10), VisitDate, 120)
           ORDER BY Day""",
        (start,),
    )
    visits_by_day = [(r.Day, r.Total) for r in cursor.fetchall()]

    cursor.execute(
        """SELECT CONVERT(varchar(10), PaidAt, 120) AS Day, SUM(Amount) AS Total
           FROM Payments WHERE PaidAt >= ?
           GROUP BY CONVERT(varchar(10), PaidAt, 120)
           ORDER BY Day""",
        (start,),
    )
    revenue_by_day = [(r.Day, round(float(r.Total), 2)) for r in cursor.fetchall()]

    cursor.execute(
        """SELECT s.ServiceName, COUNT(*) AS Total
           FROM Investigations i JOIN Services s ON s.ServiceID = i.ServiceID
           WHERE s.ServiceType = 'Lab' AND i.OrderedAt >= ?
           GROUP BY s.ServiceName ORDER BY Total DESC""",
        (start,),
    )
    top_labs = [(r.ServiceName, r.Total) for r in cursor.fetchall()]

    cursor.execute(
        """SELECT s.ServiceName, COUNT(*) AS Total
           FROM Investigations i JOIN Services s ON s.ServiceID = i.ServiceID
           WHERE s.ServiceType = 'Procedure' AND i.OrderedAt >= ?
           GROUP BY s.ServiceName ORDER BY Total DESC""",
        (start,),
    )
    top_procedures = [(r.ServiceName, r.Total) for r in cursor.fetchall()]

    cursor.execute(
        """SELECT m.MedicineName, SUM(pr.Quantity) AS Total
           FROM Prescriptions pr JOIN Medicines m ON m.MedicineID = pr.MedicineID
           WHERE pr.PrescribedAt >= ?
           GROUP BY m.MedicineName ORDER BY Total DESC""",
        (start,),
    )
    top_medicines = [(r.MedicineName, int(r.Total)) for r in cursor.fetchall()]

    cursor.execute(
        """SELECT PaymentType, SUM(Amount) AS Total
           FROM Payments WHERE PaidAt >= ?
           GROUP BY PaymentType ORDER BY Total DESC""",
        (start,),
    )
    revenue_by_type = [(r.PaymentType, round(float(r.Total), 2)) for r in cursor.fetchall()]

    cursor.execute(
        """SELECT d.FullName, COUNT(*) AS Total
           FROM Visits v JOIN Doctors d ON d.DoctorID = v.DoctorID
           WHERE v.VisitDate >= ?
           GROUP BY d.FullName ORDER BY Total DESC""",
        (start,),
    )
    visits_by_doctor = [(r.FullName, r.Total) for r in cursor.fetchall()]

    conn.close()

    charts = {
        "visits": line_chart(visits_by_day, "Visits per Day", "Visits", "#0b5d8a"),
        "revenue": line_chart(revenue_by_day, "Revenue per Day (birr)", "Birr", "#2a9d8f"),
        "labs": bar_chart(top_labs, "Most Ordered Lab Tests", "Orders"),
        "procedures": bar_chart(top_procedures, "Most Ordered Procedures", "Orders"),
        "medicines": bar_chart(top_medicines, "Most Prescribed Medicines", "Quantity", horizontal=True),
        "types": pie_chart(revenue_by_type, "Revenue by Type"),
        "doctors": bar_chart(visits_by_doctor, "Visits by Doctor", "Visits"),
    }

    return render_template(
        "report.html",
        period=period,
        period_label=period_label,
        new_patients=new_patients,
        total_visits=total_visits,
        total_revenue=total_revenue,
        dispensed=dispensed,
        charts=charts,
        top_labs=top_labs,
        top_procedures=top_procedures,
        top_medicines=top_medicines,
        revenue_by_type=revenue_by_type,
        visits_by_doctor=visits_by_doctor,
    )

if __name__ == "__main__":
    app.run(debug=True)