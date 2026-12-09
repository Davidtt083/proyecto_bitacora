from datetime import datetime, timedelta
from flask import render_template, redirect, url_for, flash, request, abort
from flask_login import login_required, current_user
from app import db
from app.main import bp
from app.models import (
    Turno, AsignacionTurno, Asistencia, PoliticaAsistencia,
    DiaFestivo, AusenciaProgramada, User
)
from app.utils import registrar_auditoria, ahora_local, utc_now, utc_a_local


def _es_admin_o_rh():
    return current_user.is_authenticated and current_user.rol in ('admin', 'rh')


def _formatear_dias_laborales(cadena_dias):
    nombres = {'1': 'Lun', '2': 'Mar', '3': 'Mié', '4': 'Jue', '5': 'Vie', '6': 'Sáb', '7': 'Dom'}
    if not cadena_dias:
        return '-'
    partes = [nombres.get(d.strip(), d.strip()) for d in cadena_dias.split(',') if d.strip()]
    return ', '.join(partes)


def _calcular_minutos_comida_desde_turno(turno):
    if not turno:
        return 60
    ent = turno.hora_entrada_oficial.hour * 60 + turno.hora_entrada_oficial.minute
    sal = turno.hora_salida_oficial.hour * 60 + turno.hora_salida_oficial.minute
    diff = sal - ent
    if diff <= 0:
        diff += 24 * 60
    esperados_min = round(turno.horas_jornada_esperadas * 60)
    return max(0, diff - esperados_min)


# ==============================================================================
# 1. CATÁLOGO DE TURNOS Y HORARIOS
# ==============================================================================

@bp.route('/admin/turnos')
@login_required
def turnos_list():
    if not _es_admin_o_rh():
        abort(403)

    turnos = Turno.query.order_by(Turno.activo.desc(), Turno.nombre).all()
    for t in turnos:
        t.dias_texto = _formatear_dias_laborales(t.dias_laborales)

    return render_template('main/turnos.html', title='Gestión de turnos y horarios', turnos=turnos)


@bp.route('/admin/turnos/nuevo', methods=['GET', 'POST'])
@bp.route('/admin/turnos/<int:turno_id>/editar', methods=['GET', 'POST'])
@login_required
def turno_form(turno_id=None):
    if not _es_admin_o_rh():
        abort(403)

    turno = Turno.query.get_or_404(turno_id) if turno_id else None
    minutos_comida_actual = _calcular_minutos_comida_desde_turno(turno)

    if request.method == 'POST':
        nombre = request.form.get('nombre', '').strip()
        tipo_jornada = request.form.get('tipo_jornada', 'diurna')
        tipo_horario = request.form.get('tipo_horario', 'fijo')
        entrada_str = request.form.get('hora_entrada_oficial', '').strip()
        salida_str = request.form.get('hora_salida_oficial', '').strip()

        try:
            minutos_comida = int(request.form.get('minutos_comida', 0))
            min_tolerancia = int(request.form.get('minutos_tolerancia', 15))
            min_bloqueo = int(request.form.get('minutos_bloqueo_falta', 30))
        except ValueError:
            flash('Verifica que los minutos ingresados sean números válidos.', 'danger')
            return render_template(
                'main/turno_form.html',
                title='Configuración de turno',
                turno=turno,
                minutos_comida=minutos_comida_actual
            )

        dias_sel = [d for d in request.form.getlist('dias_laborales') if d in {'1', '2', '3', '4', '5', '6', '7'}]

        if not nombre or not entrada_str or not salida_str or not dias_sel:
            flash('Completa el nombre, horario oficial y selecciona al menos un día laboral.', 'danger')
            return render_template(
                'main/turno_form.html',
                title='Configuración de turno',
                turno=turno,
                minutos_comida=minutos_comida
            )

        existente = Turno.query.filter(db.func.lower(Turno.nombre) == nombre.lower()).first()
        if existente and (not turno or existente.id != turno.id):
            flash('Ya existe otro turno con ese nombre.', 'danger')
            return render_template(
                'main/turno_form.html',
                title='Configuración de turno',
                turno=turno,
                minutos_comida=minutos_comida
            )

        try:
            hora_entrada = datetime.strptime(entrada_str[:5], '%H:%M').time()
            hora_salida = datetime.strptime(salida_str[:5], '%H:%M').time()
        except ValueError:
            flash('Formato de hora inválido.', 'danger')
            return render_template(
                'main/turno_form.html',
                title='Configuración de turno',
                turno=turno,
                minutos_comida=minutos_comida
            )

        entrada_min = hora_entrada.hour * 60 + hora_entrada.minute
        salida_min = hora_salida.hour * 60 + hora_salida.minute
        diff_min = salida_min - entrada_min
        if diff_min <= 0:
            diff_min += 24 * 60

        if minutos_comida < 0 or minutos_comida >= diff_min:
            flash('El tiempo de comida no puede ser mayor o igual a la duración total entre entrada y salida.', 'danger')
            return render_template(
                'main/turno_form.html',
                title='Configuración de turno',
                turno=turno,
                minutos_comida=minutos_comida
            )

        horas_esperadas = round((diff_min - minutos_comida) / 60.0, 2)

        limites_lft = {'diurna': 8.0, 'nocturna': 7.0, 'mixta': 7.5}
        max_legal = limites_lft.get(tipo_jornada, 8.0)
        if horas_esperadas <= 0 or horas_esperadas > max_legal:
            flash(
                f'El horario seleccionado suma {horas_esperadas} horas efectivas. Según el Art. 61 de la LFT, la jornada {tipo_jornada} no puede exceder de {max_legal} horas.',
                'danger'
            )
            return render_template(
                'main/turno_form.html',
                title='Configuración de turno',
                turno=turno,
                minutos_comida=minutos_comida
            )

        if min_tolerancia < 0 or min_bloqueo < min_tolerancia:
            flash('Los minutos límite de inasistencia deben ser mayores o iguales a la tolerancia "A tiempo".', 'danger')
            return render_template(
                'main/turno_form.html',
                title='Configuración de turno',
                turno=turno,
                minutos_comida=minutos_comida
            )

        dias_cadena = ','.join(sorted(dias_sel, key=int))

        if turno:
            antes = {
                'nombre': turno.nombre,
                'tipo_jornada': turno.tipo_jornada,
                'entrada': str(turno.hora_entrada_oficial),
                'salida': str(turno.hora_salida_oficial),
                'horas': turno.horas_jornada_esperadas,
                'tolerancia': turno.minutos_tolerancia
            }
            turno.nombre = nombre
            turno.tipo_jornada = tipo_jornada
            turno.tipo_horario = tipo_horario
            turno.hora_entrada_oficial = hora_entrada
            turno.hora_salida_oficial = hora_salida
            turno.horas_jornada_esperadas = horas_esperadas
            turno.minutos_tolerancia = min_tolerancia
            turno.minutos_retardo_menor = min_tolerancia
            turno.minutos_retardo_mayor = min_bloqueo
            turno.minutos_bloqueo_falta = min_bloqueo
            turno.dias_laborales = dias_cadena

            registrar_auditoria(
                tabla='turnos',
                registro_id=turno.id,
                accion='UPDATE',
                motivo='Actualización de configuración de turno',
                antes=antes,
                despues={'nombre': nombre, 'tipo_jornada': tipo_jornada, 'horas': horas_esperadas}
            )
            flash('Turno actualizado correctamente.', 'success')
        else:
            turno = Turno(
                nombre=nombre,
                tipo_jornada=tipo_jornada,
                tipo_horario=tipo_horario,
                hora_entrada_oficial=hora_entrada,
                hora_salida_oficial=hora_salida,
                horas_jornada_esperadas=horas_esperadas,
                minutos_tolerancia=min_tolerancia,
                minutos_retardo_menor=min_tolerancia,
                minutos_retardo_mayor=min_bloqueo,
                minutos_bloqueo_falta=min_bloqueo,
                dias_laborales=dias_cadena,
                activo=True
            )
            db.session.add(turno)
            db.session.flush()
            registrar_auditoria(
                tabla='turnos',
                registro_id=turno.id,
                accion='CREATE',
                motivo='Creación de nuevo turno laboral',
                despues={'nombre': nombre, 'tipo_jornada': tipo_jornada, 'horas': horas_esperadas}
            )
            flash('Nuevo turno creado correctamente.', 'success')

        db.session.commit()
        return redirect(url_for('main.turnos_list'))

    titulo = 'Editar turno' if turno else 'Nuevo turno'
    return render_template(
        'main/turno_form.html',
        title=titulo,
        turno=turno,
        minutos_comida=minutos_comida_actual
    )


@bp.route('/admin/turnos/<int:turno_id>/toggle', methods=['POST'])
@login_required
def turno_toggle(turno_id):
    if not _es_admin_o_rh():
        abort(403)

    turno = Turno.query.get_or_404(turno_id)
    antes = {'activo': turno.activo}
    turno.activo = not turno.activo

    registrar_auditoria(
        tabla='turnos',
        registro_id=turno.id,
        accion='UPDATE',
        motivo='Cambio de estado activo/inactivo del turno',
        antes=antes,
        despues={'activo': turno.activo}
    )
    db.session.commit()
    estado_txt = 'activado' if turno.activo else 'desactivado'
    flash(f'El turno "{turno.nombre}" ha sido {estado_txt}.', 'success')
    return redirect(url_for('main.turnos_list'))


@bp.route('/admin/turnos/<int:turno_id>/eliminar', methods=['POST'])
@login_required
def turno_delete(turno_id):
    if not _es_admin_o_rh():
        abort(403)

    turno = Turno.query.get_or_404(turno_id)

    asignaciones_vigentes = AsignacionTurno.query.join(
        User, AsignacionTurno.user_id == User.id
    ).filter(
        AsignacionTurno.turno_id == turno.id,
        AsignacionTurno.fecha_fin.is_(None),
        User.activo == True
    ).count()

    if asignaciones_vigentes > 0:
        flash(
            f'No se puede eliminar "{turno.nombre}" porque {asignaciones_vigentes} colaborador(es) activo(s) lo tienen asignado actualmente. Cámbiales el turno primero.',
            'danger'
        )
        return redirect(url_for('main.turnos_list'))

    Asistencia.query.filter_by(turno_id=turno.id).update({'turno_id': None})
    AsignacionTurno.query.filter_by(turno_id=turno.id).delete()

    nombre_eliminado = turno.nombre
    registrar_auditoria(
        tabla='turnos',
        registro_id=turno.id,
        accion='DELETE',
        motivo='Eliminación de turno desde el catálogo de horarios',
        antes={'nombre': nombre_eliminado, 'entrada': str(turno.hora_entrada_oficial), 'salida': str(turno.hora_salida_oficial)}
    )
    db.session.delete(turno)
    db.session.commit()

    flash(f'El turno "{nombre_eliminado}" ha sido eliminado.', 'success')
    return redirect(url_for('main.turnos_list'))


# ==============================================================================
# 2. HORARIOS ROTATIVOS, ASIGNACIÓN DE TURNOS Y AUSENCIAS PROGRAMADAS
# ==============================================================================

@bp.route('/admin/turnos/rotativos', methods=['GET', 'POST'])
@login_required
def asignar_turnos():
    if not _es_admin_o_rh():
        abort(403)

    empleados = User.query.filter(
        User.activo == True,
        User.rol != 'cliente'
    ).order_by(User.nombre).all()
    turnos = Turno.query.filter_by(activo=True).order_by(Turno.nombre).all()

    if request.method == 'POST':
        accion_form = request.form.get('accion_form', 'asignar_turno')

        if accion_form == 'registrar_ausencia':
            user_id = request.form.get('user_id', type=int)
            tipo_ausencia = request.form.get('tipo_ausencia', '').strip()
            fecha_ini_str = request.form.get('fecha_inicio_ausencia', '').strip()
            fecha_fin_str = request.form.get('fecha_fin_ausencia', '').strip()
            motivo = request.form.get('motivo_ausencia', '').strip()

            if not user_id or not tipo_ausencia or not fecha_ini_str or not fecha_fin_str:
                flash('Completa el colaborador, concepto y rango de fechas de la ausencia.', 'danger')
                return redirect(url_for('main.asignar_turnos'))

            try:
                f_ini = datetime.strptime(fecha_ini_str, '%Y-%m-%d').date()
                f_fin = datetime.strptime(fecha_fin_str, '%Y-%m-%d').date()
            except ValueError:
                flash('Formato de fechas inválido en ausencia.', 'danger')
                return redirect(url_for('main.asignar_turnos'))

            if f_fin < f_ini:
                flash('La fecha final no puede ser anterior a la fecha inicial.', 'danger')
                return redirect(url_for('main.asignar_turnos'))

            empleado = User.query.get_or_404(user_id)
            ausencia = AusenciaProgramada(
                user_id=empleado.id,
                tipo=tipo_ausencia,
                fecha_inicio=f_ini,
                fecha_fin=f_fin,
                motivo=motivo or None,
                registrado_por_id=current_user.id
            )
            db.session.add(ausencia)
            db.session.flush()

            registrar_auditoria(
                tabla='ausencias_programadas',
                registro_id=ausencia.id,
                accion='CREATE',
                motivo=f'Registro de ausencia ({tipo_ausencia}) para {empleado.nombre}',
                despues={'tipo': tipo_ausencia, 'inicio': str(f_ini), 'fin': str(f_fin)}
            )
            db.session.commit()
            flash(
                f'Ausencia "{tipo_ausencia}" registrada para {empleado.nombre} del {f_ini.strftime("%d/%m/%Y")} al {f_fin.strftime("%d/%m/%Y")}.',
                'success'
            )
            return redirect(url_for('main.asignar_turnos', user_id=empleado.id))

        else:
            user_id = request.form.get('user_id', type=int)
            turno_id = request.form.get('turno_id', type=int)
            fecha_inicio_str = request.form.get('fecha_inicio', '').strip()

            if not user_id or not turno_id or not fecha_inicio_str:
                flash('Selecciona un empleado, un turno y la fecha de inicio.', 'danger')
                return redirect(url_for('main.asignar_turnos'))

            try:
                fecha_inicio = datetime.strptime(fecha_inicio_str, '%Y-%m-%d').date()
            except ValueError:
                flash('La fecha ingresada no es válida.', 'danger')
                return redirect(url_for('main.asignar_turnos'))

            empleado = User.query.get_or_404(user_id)
            turno = Turno.query.get_or_404(turno_id)

            abierta = AsignacionTurno.query.filter(
                AsignacionTurno.user_id == empleado.id,
                db.or_(AsignacionTurno.fecha_fin.is_(None), AsignacionTurno.fecha_fin >= fecha_inicio)
            ).order_by(AsignacionTurno.fecha_inicio.desc(), AsignacionTurno.id.desc()).first()

            if abierta and abierta.fecha_inicio == fecha_inicio:
                antes = {'turno_id': abierta.turno_id}
                abierta.turno_id = turno.id
                abierta.asignado_por_id = current_user.id
                registrar_auditoria(
                    tabla='asignacion_turnos',
                    registro_id=abierta.id,
                    accion='UPDATE',
                    motivo=f'Cambio de turno en fecha {fecha_inicio} para {empleado.nombre}',
                    antes=antes,
                    despues={'turno_id': turno.id}
                )
            else:
                if abierta and abierta.fecha_inicio < fecha_inicio:
                    abierta.fecha_fin = fecha_inicio - timedelta(days=1)

                nueva = AsignacionTurno(
                    user_id=empleado.id,
                    turno_id=turno.id,
                    fecha_inicio=fecha_inicio,
                    asignado_por_id=current_user.id
                )
                db.session.add(nueva)
                db.session.flush()
                registrar_auditoria(
                    tabla='asignacion_turnos',
                    registro_id=nueva.id,
                    accion='CREATE',
                    motivo=f'Asignación/rotación de turno "{turno.nombre}" desde {fecha_inicio}',
                    despues={'user_id': empleado.id, 'turno_id': turno.id, 'fecha_inicio': str(fecha_inicio)}
                )

            db.session.commit()
            flash(f'Turno "{turno.nombre}" asignado a {empleado.nombre} a partir del {fecha_inicio.strftime("%d/%m/%Y")}.', 'success')
            return redirect(url_for('main.asignar_turnos', user_id=empleado.id))

    filtro_user_id = request.args.get('user_id', type=int)

    query_hist = AsignacionTurno.query
    query_aus = AusenciaProgramada.query
    if filtro_user_id:
        query_hist = query_hist.filter_by(user_id=filtro_user_id)
        query_aus = query_aus.filter_by(user_id=filtro_user_id)

    historial = query_hist.order_by(AsignacionTurno.fecha_inicio.desc(), AsignacionTurno.id.desc()).limit(100).all()
    ausencias = query_aus.order_by(AusenciaProgramada.fecha_inicio.desc()).limit(100).all()
    hoy_str = ahora_local().date().strftime('%Y-%m-%d')

    return render_template(
        'main/asignar_turnos.html',
        title='Horarios rotativos, asignaciones y ausencias',
        empleados=empleados,
        turnos=turnos,
        historial=historial,
        ausencias=ausencias,
        filtro_user_id=filtro_user_id,
        hoy_str=hoy_str
    )


@bp.route('/admin/ausencias/<int:ausencia_id>/eliminar', methods=['POST'])
@login_required
def eliminar_ausencia(ausencia_id):
    if not _es_admin_o_rh():
        abort(403)

    ausencia = AusenciaProgramada.query.get_or_404(ausencia_id)
    registrar_auditoria(
        tabla='ausencias_programadas',
        registro_id=ausencia.id,
        accion='DELETE',
        motivo='Eliminación de ausencia programada',
        antes={'user_id': ausencia.user_id, 'tipo': ausencia.tipo, 'inicio': str(ausencia.fecha_inicio)}
    )
    db.session.delete(ausencia)
    db.session.commit()
    flash('Ausencia programada eliminada.', 'success')
    return redirect(url_for('main.asignar_turnos'))


# ==============================================================================
# 3. POLÍTICAS DE ASISTENCIA Y DÍAS FESTIVOS
# ==============================================================================

@bp.route('/admin/politicas', methods=['GET', 'POST'])
@login_required
def politicas_y_festivos():
    if not _es_admin_o_rh():
        abort(403)

    politica = PoliticaAsistencia.query.filter_by(empresa='GENERAL').first()
    if not politica:
        politica = PoliticaAsistencia(empresa='GENERAL')
        db.session.add(politica)
        db.session.commit()

    if request.method == 'POST':
        accion_form = request.form.get('accion_form', '')

        if accion_form == 'guardar_politica':
            try:
                umbral = int(request.form.get('umbral_retardos_falta', 3))
            except ValueError:
                umbral = 3

            if umbral < 1:
                flash('El umbral de retardos debe ser al menos 1.', 'danger')
                return redirect(url_for('main.politicas_y_festivos'))

            antes = {
                'umbral_retardos_falta': politica.umbral_retardos_falta,
                'periodo_acumulacion': politica.periodo_acumulacion,
                'bloquear_entrada_sin_geo': politica.bloquear_entrada_sin_geo,
                'solo_admin_autoriza_triples': politica.solo_admin_autoriza_triples,
            }

            politica.umbral_retardos_falta = umbral
            politica.periodo_acumulacion = request.form.get('periodo_acumulacion', 'mes_calendario')
            politica.bloquear_entrada_sin_geo = bool(request.form.get('bloquear_entrada_sin_geo'))
            politica.solo_admin_autoriza_triples = bool(request.form.get('solo_admin_autoriza_triples'))
            politica.updated_at = utc_now()

            despues = {
                'umbral_retardos_falta': politica.umbral_retardos_falta,
                'periodo_acumulacion': politica.periodo_acumulacion,
                'bloquear_entrada_sin_geo': politica.bloquear_entrada_sin_geo,
                'solo_admin_autoriza_triples': politica.solo_admin_autoriza_triples,
            }

            registrar_auditoria(
                tabla='politicas_asistencia',
                registro_id=politica.id,
                accion='UPDATE',
                motivo='Actualización de políticas generales de asistencia',
                antes=antes,
                despues=despues
            )
            db.session.commit()
            flash('Políticas de asistencia guardadas correctamente.', 'success')
            return redirect(url_for('main.politicas_y_festivos'))

        elif accion_form == 'agregar_festivo':
            fecha_str = request.form.get('fecha_festivo', '').strip()
            descripcion = request.form.get('descripcion_festivo', '').strip()
            es_oficial = bool(request.form.get('es_oficial_lft'))

            if not fecha_str or not descripcion:
                flash('Ingresa la fecha y descripción del día festivo.', 'danger')
                return redirect(url_for('main.politicas_y_festivos'))

            try:
                fecha_obj = datetime.strptime(fecha_str, '%Y-%m-%d').date()
            except ValueError:
                flash('Formato de fecha inválido.', 'danger')
                return redirect(url_for('main.politicas_y_festivos'))

            if DiaFestivo.query.filter_by(fecha=fecha_obj).first():
                flash('Esa fecha ya está registrada como día festivo.', 'danger')
                return redirect(url_for('main.politicas_y_festivos'))

            festivo = DiaFestivo(
                fecha=fecha_obj,
                descripcion=descripcion,
                es_oficial_lft=es_oficial
            )
            db.session.add(festivo)
            db.session.flush()

            registrar_auditoria(
                tabla='dias_festivos',
                registro_id=festivo.id,
                accion='CREATE',
                motivo='Registro de día festivo o inhábil',
                despues={'fecha': str(fecha_obj), 'descripcion': descripcion, 'es_oficial_lft': es_oficial}
            )
            db.session.commit()
            flash('Día festivo agregado correctamente.', 'success')
            return redirect(url_for('main.politicas_y_festivos'))

    festivos = DiaFestivo.query.order_by(DiaFestivo.fecha.asc()).all()
    ultima_actualizacion = None
    if politica.updated_at:
        ultima_local = utc_a_local(politica.updated_at, current_user.zona_horaria)
        ultima_actualizacion = ultima_local.strftime('%d/%m/%Y %H:%M hrs')

    return render_template(
        'main/politicas.html',
        title='Políticas de asistencia y días festivos',
        politica=politica,
        festivos=festivos,
        ultima_actualizacion=ultima_actualizacion
    )


@bp.route('/admin/festivos/<int:festivo_id>/eliminar', methods=['POST'])
@login_required
def eliminar_festivo(festivo_id):
    if not _es_admin_o_rh():
        abort(403)

    festivo = DiaFestivo.query.get_or_404(festivo_id)
    registrar_auditoria(
        tabla='dias_festivos',
        registro_id=festivo.id,
        accion='DELETE',
        motivo='Eliminación de día festivo',
        antes={'fecha': str(festivo.fecha), 'descripcion': festivo.descripcion}
    )
    db.session.delete(festivo)
    db.session.commit()
    flash('Día festivo eliminado.', 'success')
    return redirect(url_for('main.politicas_y_festivos'))