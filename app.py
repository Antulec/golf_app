import os
import io
import pandas as pd
from datetime import datetime
from flask import Flask, request, render_template, redirect, url_for, send_file, flash, abort, jsonify, session
from werkzeug.security import generate_password_hash, check_password_hash
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, login_required, logout_user, current_user
from sqlalchemy import select
from functools import wraps
import json
from translations import TEXT

# --- CONFIGURATION ---
BASE_DIR = os.path.abspath(os.path.dirname(__file__))

app = Flask(__name__)
app.config['SECRET_KEY'] = 'golf-secret-key-999'
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///' + os.path.join(BASE_DIR, 'golf_stats.db')
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db = SQLAlchemy(app)
login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = 'login'

# --- MODELS ---
class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(150), unique=True, nullable=False)
    password = db.Column(db.String(150), nullable=False)
    is_admin = db.Column(db.Boolean, default=False)
    sessions = db.relationship('GolfSession', backref='owner', lazy=True, cascade="all, delete")

class GolfSession(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    session_name = db.Column(db.String(150), nullable=False)
    csv_content = db.Column(db.Text, nullable=False) 
    upload_date = db.Column(db.DateTime, default=datetime.utcnow)
    # Stores list of ignored row indices (e.g. "[0, 5, 12]")
    mishits = db.Column(db.Text, default='[]')
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)

# --- INITIALIZATION ---
with app.app_context():
    db.create_all()
    
    # Ensure Admin Exists
    admin_user = db.session.execute(select(User).filter_by(username='Szefu')).scalar_one_or_none()
    if not admin_user:
        hashed_pw = generate_password_hash('Sigma123')
        new_admin = User(username='Szefu', password=hashed_pw, is_admin=True)
        db.session.add(new_admin)
        db.session.commit()
        print(">>> Admin 'Szefu' created.")

@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))

def admin_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not current_user.is_authenticated or not current_user.is_admin:
            abort(403)
        return f(*args, **kwargs)
    return decorated_function

# --- DATA PROCESSING HELPER ---
def clean_and_round_data(file_stream):
    """
    Reads CSV, merges units into headers, rounds numbers, 
    and returns CSV string.
    """
    try:
        df = pd.read_csv(file_stream)
    except Exception as e:
        print(f"Error reading CSV: {e}")
        return None

    if df.empty: return ""
    
    # 1. Extract Units from the first row (index 0)
    units_row = df.iloc[0]
    
    # 2. Create New Header Names (Column Name + Unit)
    new_columns = []
    for col, unit in zip(df.columns, units_row):
        # Check if unit is valid text (not NaN and not empty)
        if pd.notna(unit) and str(unit).strip() != '':
            new_columns.append(f"{col} {str(unit)}")
        else:
            new_columns.append(col)
            
    # Assign new headers
    df.columns = new_columns
    
    # 3. Drop the units row so it doesn't appear in the data
    data_df = df.iloc[1:].copy()
    
    # 4. Rounding Logic
    for col in data_df.columns:
        converted = pd.to_numeric(data_df[col], errors='coerce')
        if converted.notna().sum() > 0:
             non_na_total = data_df[col].notna().sum()
             numeric_total = converted.notna().sum()
             # If mostly numbersx (>90%), round it
             if non_na_total > 0 and (numeric_total / non_na_total > 0.9):
                 data_df[col] = converted.round(2)
    
    # Return as CSV String
    return data_df.to_csv(index=False)
# --- NEW HELPER: TRANSLATE HEADERS ---
def translate_df_headers(df, lang_code):
    """Renames DataFrame columns based on the selected language."""
    if lang_code not in TEXT: return df
    
    t = TEXT[lang_code]
    new_cols = []
    
    for col in df.columns:
        c_lower = col.lower()
        
        # 1. Extract Unit (e.g. "[mph]")
        unit = ""
        if '[' in col:
            # Grab everything from [ onwards
            unit = col[col.find('['):] 
        
        # 2. Identify Column Type
        # We check for keywords and map to the translations in translations.py
        translated_name = col # Default to keeping original
        
        if 'typ' in c_lower or 'club' in c_lower: translated_name = t.get('col_club', 'Club')
        elif 'pręd. kija' in c_lower or 'club speed' in c_lower: translated_name = t.get('col_club_speed', 'Club Speed')
        elif 'piłki' in c_lower or 'ball speed' in c_lower: translated_name = t.get('col_ball_speed', 'Ball Speed')
        elif 'lotu' in c_lower or 'carry' in c_lower: translated_name = t.get('col_carry', 'Carry')
        elif 'całk' in c_lower or 'total' in c_lower: translated_name = t.get('col_total', 'Total')
        elif 'odchylenia' in c_lower or 'side' in c_lower or 'offline' in c_lower: translated_name = t.get('col_side', 'Side')
        elif 'efektywność' in c_lower or 'smash' in c_lower: translated_name = t.get('col_smash', 'Smash')
        elif 'rotacja' in c_lower or 'spin' in c_lower: translated_name = t.get('col_spin', 'Spin')
        elif 'startu' in c_lower or 'launch' in c_lower: translated_name = t.get('col_launch', 'Launch')
        elif 'ścieżka' in c_lower or 'path' in c_lower: translated_name = t.get('col_path', 'Path')
        elif 'lico' in c_lower or 'face' in c_lower: translated_name = t.get('col_face', 'Face')
        
        # 3. Re-attach Unit
        if unit and unit not in translated_name:
            translated_name += " " + unit
            
        new_cols.append(translated_name)
        
    df.columns = new_cols
    return df
# --- LANGUAGE SETTINGS ---
@app.context_processor
def inject_globals():
    # This makes 't' (translations) and 'lang' available in ALL HTML templates
    lang = session.get('lang', 'en')
    return dict(t=TEXT[lang], lang=lang)

@app.route('/set_lang/<lang_code>')
def set_lang(lang_code):
    if lang_code in ['en', 'pl']:
        session['lang'] = lang_code
    return redirect(request.referrer or url_for('dashboard'))

# --- ROUTES ---

@app.route('/')
def home():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard'))
    return render_template('home.html')

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        user = db.session.execute(select(User).filter_by(username=username)).scalar_one_or_none()
        
        if user and check_password_hash(user.password, password):
            login_user(user)
            return redirect(url_for('dashboard'))
        else:
            flash(TEXT[session.get('lang','en')]['login_failed'], 'error')
    return render_template('login.html')

@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        if db.session.execute(select(User).filter_by(username=username)).scalar_one_or_none():
            flash('Username exists.', 'error')
        else:
            new_user = User(username=username, password=generate_password_hash(password))
            db.session.add(new_user)
            db.session.commit()
            login_user(new_user)
            return redirect(url_for('dashboard'))
    return render_template('register.html')

@app.route('/reset-szefu')
def reset_szefu():
    user = db.session.execute(select(User).filter_by(username='Szefu')).scalar_one_or_none()
    hashed_pw = generate_password_hash('Sigma123')
    if user:
        user.password = hashed_pw
        user.is_admin = True
    else:
        db.session.add(User(username='Szefu', password=hashed_pw, is_admin=True))
    db.session.commit()
    return "Szefu reset to Admin / Sigma123. <a href='/login'>Login</a>"

@app.route('/dashboard', methods=['GET', 'POST'])
@login_required
def dashboard():
    if request.method == 'POST':
        f = request.files.get('file')
        if f and f.filename.endswith('.csv'):
            csv = clean_and_round_data(f)
            if csv:
                name = request.form.get('custom_name') or f.filename
                db.session.add(GolfSession(session_name=name, csv_content=csv, owner=current_user))
                db.session.commit()
                flash(TEXT[session.get('lang','en')]['upload_success'], 'success')
            else: flash(TEXT[session.get('lang','en')]['upload_error'], 'error')
            return redirect(url_for('dashboard'))

    sessions = db.session.execute(select(GolfSession).filter_by(user_id=current_user.id).order_by(GolfSession.upload_date.desc())).scalars().all()
    
    stats = {'total_shots': 0, 'max_dist': 0, 'max_speed': 0, 'session_count': len(sessions)}
    
    for s in sessions:
        try:
            df = pd.read_csv(io.StringIO(s.csv_content))
            
            # --- EXCLUDE MISHITS FROM DASHBOARD STATS ---
            if s.mishits:
                ignored = json.loads(s.mishits)
                df = df.drop(index=ignored, errors='ignore')
            # -------------------------------------------

            if not df.empty:
                stats['total_shots'] += len(df)
                d_col = next((c for c in df.columns if 'całk' in c.lower() or 'total' in c.lower()), None)
                if d_col: 
                    # Filter 0s
                    val = pd.to_numeric(df[d_col], errors='coerce')
                    val = val[val > 0].max()
                    if pd.notna(val) and val > stats['max_dist']: stats['max_dist'] = val
                
                s_col = next((c for c in df.columns if 'pręd. kija' in c.lower() or 'speed' in c.lower()), None)
                if s_col: 
                    val = pd.to_numeric(df[s_col], errors='coerce')
                    val = val[val > 0].max()
                    if pd.notna(val) and val > stats['max_speed']: stats['max_speed'] = val
        except: continue
    
    stats['max_dist'] = round(stats['max_dist'], 2)
    stats['max_speed'] = round(stats['max_speed'], 2)

    return render_template('dashboard.html', files=sessions, user=current_user, stats=stats)
@app.route('/view/<int:session_id>')
@login_required
def view_file(session_id):
    session_obj = db.session.get(GolfSession, session_id)
    if not session_obj or (session_obj.owner != current_user and not current_user.is_admin):
        return "Unauthorized", 403
    
    # 1. Read CSV
    df = pd.read_csv(io.StringIO(session_obj.csv_content))

    # 2. Translate Headers (Apply Language)
    # We grab the language from the session, defaulting to 'en'
    current_lang = session.get('lang', 'en')
    df = translate_df_headers(df, current_lang)

    # 3. Deduplicate Column Names
    # (Essential because translation might create duplicates, or CSV had them)
    new_cols = []
    seen_cols = {}
    for col in df.columns:
        if col in seen_cols:
            seen_cols[col] += 1
            new_cols.append(f"{col}.{seen_cols[col]}")
        else:
            seen_cols[col] = 0
            new_cols.append(col)
    df.columns = new_cols
    
    # 4. Generate Outputs
    table_html = df.to_html(classes='data-table', index=False, border=0)
    saved_mishits = json.loads(session_obj.mishits) if session_obj.mishits else []
    
    return render_template('view.html', 
                           table_html=table_html, 
                           filename=session_obj.session_name, 
                           json_data=df.to_json(orient='records'), 
                           columns=df.columns.tolist(),
                           session_id=session_obj.id, 
                           saved_mishits=saved_mishits)
# --- NEW: DELETE SESSION ROUTE ---
@app.route('/delete/<int:session_id>')
@login_required
def delete_session(session_id):
    # 1. Find the session
    session = db.session.get(GolfSession, session_id)
    
    # 2. Security Check: Ensure it exists AND belongs to the logged-in user (or Admin)
    if session and (session.owner == current_user or current_user.is_admin):
        db.session.delete(session)
        db.session.commit()
        flash(TEXT[session.get('lang','en')]['delete_success'], 'success')
    else:
        flash('Unauthorized or session not found.', 'error')
        
    # 3. Go back to dashboard
    return redirect(url_for('dashboard'))

# --- NEW API: SAVE MISHITS ---
@app.route('/api/toggle_mishit/<int:session_id>', methods=['POST'])
@login_required
def toggle_mishit(session_id):
    session = db.session.get(GolfSession, session_id)
    if not session or (session.owner != current_user and not current_user.is_admin):
        return jsonify({'error': 'Unauthorized'}), 403
    
    data = request.json
    row_index = data.get('index')
    
    # Load existing list or create new
    current_mishits = json.loads(session.mishits) if session.mishits else []
    
    if row_index in current_mishits:
        current_mishits.remove(row_index) # Uncheck
    else:
        current_mishits.append(row_index) # Check
        
    session.mishits = json.dumps(current_mishits)
    db.session.commit()
    
    return jsonify({'success': True, 'mishits': current_mishits})

@app.route('/download/<int:session_id>')
@login_required
def download_file(session_id):
    session = db.session.get(GolfSession, session_id)
    if not session or (session.owner != current_user and not current_user.is_admin):
        return "Unauthorized", 403
        
    df = pd.read_csv(io.StringIO(session.csv_content))
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        df.to_excel(writer, index=False)
    output.seek(0)
    
    return send_file(
        output, 
        as_attachment=True, 
        download_name=f"{session.session_name}.xlsx",
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )

@app.route('/admin')
@login_required
@admin_required
def admin_panel():
    users = db.session.execute(select(User)).scalars().all()
    return render_template('admin.html', users=users)

@app.route('/admin/delete/<int:user_id>')
@login_required
@admin_required
def delete_user(user_id):
    if user_id == current_user.id:
        flash("Cannot delete yourself.", "error")
        return redirect(url_for('admin_panel'))
    user = db.session.get(User, user_id)
    if user:
        db.session.delete(user)
        db.session.commit()
    return redirect(url_for('admin_panel'))

@app.route('/admin/toggle_admin/<int:user_id>')
@login_required
@admin_required
def toggle_admin(user_id):
    if user_id == current_user.id: return redirect(url_for('admin_panel'))
    user = db.session.get(User, user_id)
    if user:
        user.is_admin = not user.is_admin
        db.session.commit()
    return redirect(url_for('admin_panel'))

@app.route('/logout')
@login_required
def logout():
    logout_user()
    return redirect(url_for('login'))

@app.route('/trends')
@login_required
def trends():
    sessions = db.session.execute(
        select(GolfSession)
        .filter_by(user_id=current_user.id)
        .order_by(GolfSession.upload_date.asc())
    ).scalars().all()
    
    trend_data = []
    all_clubs = set()
    all_clubs.add("All Clubs")
    bag_frames = []

    for s in sessions:
        try:
            df = pd.read_csv(io.StringIO(s.csv_content))
            
            if s.mishits:
                df = df.drop(index=json.loads(s.mishits), errors='ignore')

            if df.empty: continue
            
            # Column Detection
            carry_col = next((c for c in df.columns if any(k in c.lower() for k in ['lotu', 'carry', 'flight'])), None)
            total_col = next((c for c in df.columns if any(k in c.lower() for k in ['całk', 'total'])), None)
            if not total_col and not carry_col:
                total_col = next((c for c in df.columns if 'dist' in c.lower()), None)

            speed_col = next((c for c in df.columns if any(k in c.lower() for k in ['piłki', 'ball speed', 'kija', 'club speed'])), None)
            club_col = next((c for c in df.columns if any(k in c.lower() for k in ['typ', 'club', 'type'])), None)

            def get_metric_series(col_name):
                if not col_name: return None
                series = pd.to_numeric(df[col_name], errors='coerce')
                if '[yds]' in col_name.lower(): series = series * 0.9144
                if '[mph]' in col_name.lower(): series = series * 1.60934
                return series

            s_carry = get_metric_series(carry_col)
            s_total = get_metric_series(total_col)
            s_speed = get_metric_series(speed_col)
            
            # Trend Data
            entry = { "date": s.upload_date.strftime('%b %d'), "clubs": {} }
            def safe_mean(ser): return ser[ser > 0].mean() if ser is not None else 0

            if s_carry is not None or s_total is not None:
                entry["clubs"]["All Clubs"] = { 
                    "carry": round(safe_mean(s_carry), 2), 
                    "total": round(safe_mean(s_total), 2), 
                    "speed": round(safe_mean(s_speed), 2) 
                }

            if club_col:
                temp = df[[club_col]].copy()
                if s_carry is not None: temp['Carry'] = s_carry
                if s_total is not None: temp['Total'] = s_total
                if s_speed is not None: temp['Speed'] = s_speed
                
                clean_bag = temp.copy()
                clean_bag.columns = ['Club'] + list(temp.columns[1:])
                bag_frames.append(clean_bag)

                grp = temp.groupby(club_col)
                for name, g in grp:
                    c_name = str(name).strip()
                    vc = g[g['Carry']>0]['Carry'].mean() if 'Carry' in g else 0
                    vt = g[g['Total']>0]['Total'].mean() if 'Total' in g else 0
                    vs = g[g['Speed']>0]['Speed'].mean() if 'Speed' in g else 0
                    
                    if vc > 0 or vt > 0:
                        entry["clubs"][c_name] = { "carry": round(vc, 2), "total": round(vt, 2), "speed": round(vs, 2) }
                        all_clubs.add(c_name)

            if entry["clubs"]: trend_data.append(entry)

        except Exception as e:
            print(f"Error in trends: {e}")
            continue

    # Bag Mapping Aggregation
    bag_labels = []
    bag_carry = []
    bag_total = []
    box_data = []

    if bag_frames:
        full_bag = pd.concat(bag_frames)
        stats = full_bag.groupby('Club')[['Carry', 'Total']].mean()
        if 'Carry' in stats.columns:
            stats = stats.sort_values('Carry', ascending=False)
        
        bag_labels = stats.index.tolist()
        bag_carry = stats['Carry'].round(2).fillna(0).tolist() if 'Carry' in stats else []
        bag_total = stats['Total'].round(2).fillna(0).tolist() if 'Total' in stats else []
        
        # --- BOX PLOT DATA (Updated Format) ---
        if 'Carry' in full_bag.columns:
            valid_shots = full_bag[full_bag['Carry'] > 0]
            desc = valid_shots.groupby('Club')['Carry'].describe()
            
            for club in bag_labels:
                if club in desc.index:
                    row = desc.loc[club]
                    # Use Object format {min, q1, median, q3, max}
                    box_data.append({
                        'min': round(row['min'], 2),
                        'q1': round(row['25%'], 2),
                        'median': round(row['50%'], 2),
                        'q3': round(row['75%'], 2),
                        'max': round(row['max'], 2)
                    })
                else:
                    box_data.append(None)

    return render_template('trends.html', 
                           trend_data=trend_data, 
                           all_clubs=sorted(list(all_clubs)),
                           bag_labels=bag_labels,
                           bag_carry=bag_carry,
                           bag_total=bag_total,
                           box_data=box_data)

if __name__ == '__main__':
    app.run(debug=True, port=5000)