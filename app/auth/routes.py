from datetime import date
from flask import render_template, redirect, url_for, flash, request, abort
from flask_login import login_user, logout_user, current_user, login_required
from app import db
from app.auth import bp
from app.auth.forms import LoginForm, RegistrationForm
from app.models import User, Turno, AsignacionTurno
from app.utils import registrar_auditoria, ahora_local


def _cargar_opciones_registro(form):
    jefes = User.query.filter(
        User.activo == True,
        User.rol.in_(['jefe', 'rh', 'admin'])
    ).order_by(User.nombre).all()
    form.jefe_id.choices = [(0, '--- Sin jefe asignado ---')] + [
        (j.id, f"{j.nombre} ({j.rol.upper()})") for j in jefes
    ]

    turnos = Turno.query.filter_by(activo=True).order_by(Turno.nombre).all()
    form.turno_id.choices = [(0, '--- Sin turno inicial ---')] + [
        (t.id, t.nombre) for t in turnos
    ]

    # Si es RH, no puede crear cuentas con rol Administrador Maestro
    if current_user.rol == 'rh':
        form.rol.choices = [c for c in form.rol.choices if c[0] != 'admin']


@bp.route('/register', methods=['GET', 'POST'])
@login_required
def register():
    if current_user.rol not in ('admin', 'rh'):
        abort(403)

    form = RegistrationForm()
    _cargar_opciones_registro(form)

    if request.method == 'GET' and not form.fecha_ingreso.data:
        form.fecha_ingreso.data = ahora_local().date()

    if form.validate_on_submit():
        if current_user.rol == 'rh' and form.rol.data == 'admin':
            abort(403)

        jefe_sel = User.query.get(form.jefe_id.data) if form.jefe_id.data and form.jefe_id.data > 0 else None
        nombre_jefe_texto = (form.jefe_directo.data or '').strip() or (jefe_sel.nombre if jefe_sel else 'Por definir')
        cargo_jefe_texto = (form.cargo_jefe.data or '').strip() or (jefe_sel.puesto if jefe_sel and jefe_sel.puesto else 'Supervisor')

        user = User(
            nombre=form.nombre.data.strip(),
            email=form.email.data.strip().lower(),
            telefono=form.telefono.data.strip(),
            empresa=form.empresa.data,
            empresa_origen=form.empresa_origen.data,
            rol=form.rol.data,
            jefe_id=jefe_sel.id if jefe_sel else None,
            jefe_directo=nombre_jefe_texto,
            puesto=form.puesto.data.strip(),
            cargo_jefe=cargo_jefe_texto,
            proyecto_actual=(form.proyecto_actual.data or '').strip() or 'General',
            zona_horaria=form.zona_horaria.data,
            modalidad_trabajo=form.modalidad_trabajo.data,
            aplica_horas_extra=form.aplica_horas_extra.data,
            fecha_ingreso=form.fecha_ingreso.data or date.today(),
            activo=(form.status.data == '1')
        )
        user.set_password(form.password.data)
        db.session.add(user)
        db.session.flush()  # Obtiene el ID del usuario antes de cerrar commit

        if form.turno_id.data and form.turno_id.data > 0:
            asignacion = AsignacionTurno(
                user_id=user.id,
                turno_id=form.turno_id.data,
                fecha_inicio=user.fecha_ingreso or date.today(),
                asignado_por_id=current_user.id
            )
            db.session.add(asignacion)

        registrar_auditoria(
            tabla='users',
            registro_id=user.id,
            accion='CREATE',
            motivo='Alta de usuario en el sistema',
            despues={
                'nombre': user.nombre,
                'email': user.email,
                'rol': user.rol,
                'empresa': user.empresa,
                'jefe_id': user.jefe_id,
                'zona_horaria': user.zona_horaria,
                'modalidad_trabajo': user.modalidad_trabajo
            }
        )
        db.session.commit()

        flash('¡Registro exitoso! El usuario ya fue dado de alta.', 'registrado')
        return render_template('auth/register.html', title='Registro', form=form)

    if request.method == 'POST' and not form.validate_on_submit():
        print("❌ Errores en el registro de usuario:", form.errors)
        flash('Por favor revisa los campos marcados en rojo. Hay información faltante o incorrecta.', 'danger')

    return render_template('auth/register.html', title='Registro', form=form)


@bp.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('main.index'))

    form = LoginForm()

    if form.validate_on_submit():
        email_ingresado = form.email.data.strip().lower()
        user = User.query.filter(db.func.lower(User.email) == email_ingresado).first()

        if user is None:
            flash('El correo electrónico no está registrado.', 'danger')
            return redirect(url_for('auth.login'))

        if not user.activo:
            flash('Tu cuenta se encuentra inactiva (No vigente). Por favor, contacta al administrador o RH.', 'danger')
            return redirect(url_for('auth.login'))

        if not user.check_password(form.password.data):
            flash('La contraseña es incorrecta. Por favor, verifica tus datos.', 'danger')
            return redirect(url_for('auth.login'))

        login_user(user)
        flash(f'¡Bienvenido de nuevo, {user.nombre}!', 'success')

        if user.rol == 'cliente':
            return redirect(url_for('main.cliente_dashboard'))

        next_page = request.args.get('next')
        return redirect(next_page) if next_page else redirect(url_for('main.index'))

    return render_template('auth/login.html', title='Iniciar Sesión', form=form)


@bp.route('/logout')
def logout():
    logout_user()
    flash('Has cerrado sesión correctamente.', 'success')
    return redirect(url_for('auth.login'))