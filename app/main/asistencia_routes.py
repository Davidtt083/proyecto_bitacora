from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from flask import render_template, redirect, url_for, flash, request
from flask_login import login_required, current_user
from app import db
from app.main import bp
from app.models import (
    Asistencia, AsignacionTurno, PoliticaAsistencia,
    DiaFestivo, AutorizacionHorasExtra
)
from app.utils import (
    utc_now, utc_a_local, ahora_local,
    obtener_ip_cliente, registrar_auditoria
)


def _obtener_turno_para_fecha(user_id, fecha):
    asig = AsignacionTurno.query.filter(
        AsignacionTurno.user_id == user_id,
        AsignacionTurno.fecha_inicio <= fecha,
        db.or_(AsignacionTurno.fecha_fin.is_(None), AsignacionTurno.fecha_fin >= fecha)
    ).order_by(AsignacionTurno.fecha_inicio.desc(), AsignacionTurno.id.desc()).first()
    return asig.turno if (asig and asig.turno) else None


def _obtener_politica_general():
    politica = PoliticaAsistencia.query.filter_by(empresa='GENERAL').first()
    if not politica:
        politica = PoliticaAsistencia(empresa='GENERAL')
        db.session.add(politica)
        db.session.commit()
    return politica


def _calcular_comida_turno(turno):
    if not turno:
        return 0
    ent = turno.hora_entrada_oficial.hour * 60 + turno.hora_entrada_oficial.minute
    sal = turno.hora_salida_oficial.hour * 60 + turno.hora_salida_oficial.minute
    diff = sal - ent
    if diff <= 0:
        diff += 24 * 60
    esperados = int(round(turno.horas_jornada_esperadas * 60))
    return max(0, diff - esperados)


def _buscar_asistencia_abierta(user, hoy_local, ahora_dt_local):
    """
    Busca si el empleado tiene una jornada abierta (entrada sin salida):
    - De hoy mismo, o
    - De ayer si su turno es nocturno (cruza medianoche).
    """
    asist_hoy = Asistencia.query.filter_by(user_id=user.id, fecha_laboral=hoy_local).first()
    if asist_hoy:
        return asist_hoy, False

    ayer = hoy_local - timedelta(days=1)
    asist_ayer = Asistencia.query.filter_by(user_id=user.id, fecha_laboral=ayer).first()
    if asist_ayer and asist_ayer.hora_entrada_utc and not asist_ayer.hora_salida_utc:
        turno_ayer = asist_ayer.turno or _obtener_turno_para_fecha(user.id, ayer)
        if turno_ayer and turno_ayer.hora_salida_oficial <= turno_ayer.hora_entrada_oficial:
            return asist_ayer, False
        return None, True

    return None, False


# ==============================================================================
# 1. CHECADOR DE ASISTENCIA (ENTRADA Y SALIDA)
# ==============================================================================

@bp.route('/asistencia/checador', methods=['GET', 'POST'])
@login_required
def checador():
    if current_user.rol == 'cliente':
        return redirect(url_for('main.cliente_dashboard'))

    zona = current_user.zona_horaria or 'America/Mexico_City'
    tz = ZoneInfo(zona)
    ahora_dt = ahora_local(zona)
    hoy_local = ahora_dt.date()

    politica = _obtener_politica_general()
    asistencia_activa, olvido_salida_ayer = _buscar_asistencia_abierta(current_user, hoy_local, ahora_dt)

    turno_vigente_hoy = _obtener_turno_para_fecha(current_user.id, hoy_local)

    # Si hoy tenía un bloqueo/pendiente sin entrada y el admin ya le cambió el turno, sincronizar automáticamente
    if (
        asistencia_activa
        and asistencia_activa.fecha_laboral == hoy_local
        and not asistencia_activa.hora_entrada_utc
        and turno_vigente_hoy
        and asistencia_activa.turno_id != turno_vigente_hoy.id
    ):
        asistencia_activa.turno_id = turno_vigente_hoy.id
        asistencia_activa.requiere_desbloqueo = False
        asistencia_activa.estatus_entrada = 'Pendiente'
        asistencia_activa.minutos_retardo = 0
        db.session.commit()

    if asistencia_activa and asistencia_activa.fecha_laboral < hoy_local and asistencia_activa.turno:
        turno_hoy = asistencia_activa.turno
    else:
        turno_hoy = turno_vigente_hoy or (asistencia_activa.turno if asistencia_activa else None)

    festivo_hoy = DiaFestivo.query.filter_by(fecha=hoy_local).first()
    dias_laborales_turno = set()
    if turno_hoy and turno_hoy.dias_laborales:
        dias_laborales_turno = {d.strip() for d in turno_hoy.dias_laborales.split(',') if d.strip()}
    es_dia_laboral_turno = str(hoy_local.isoweekday()) in dias_laborales_turno if turno_hoy else False

    requiere_geo = current_user.modalidad_trabajo in ('home_office', 'campo', 'hibrido')

    if request.method == 'POST':
        accion = request.form.get('accion', '')

        if request.form.get('aceptar_privacidad') == '1' and not current_user.acepto_geolocalizacion:
            current_user.acepto_geolocalizacion = True
            current_user.fecha_consentimiento_geo = utc_now()
            registrar_auditoria(
                tabla='users',
                registro_id=current_user.id,
                accion='UPDATE',
                motivo='Aceptación de aviso de privacidad para geolocalización',
                antes={'acepto_geolocalizacion': False},
                despues={'acepto_geolocalizacion': True}
            )

        if requiere_geo and not current_user.acepto_geolocalizacion:
            db.session.rollback()
            flash('Debes aceptar el aviso de privacidad para registrar asistencia en tu modalidad actual.', 'danger')
            return redirect(url_for('main.checador'))

        lat = request.form.get('latitud', type=float)
        lng = request.form.get('longitud', type=float)
        precision = request.form.get('precision_geo', type=float)
        ip_actual = obtener_ip_cliente()

        sin_ubicacion = requiere_geo and (lat is None or lng is None)
        if sin_ubicacion and politica.bloquear_entrada_sin_geo:
            db.session.rollback()
            flash(
                'Tu dispositivo no compartió la ubicación. Activa el GPS/ubicación en tu navegador e intenta de nuevo.',
                'danger'
            )
            return redirect(url_for('main.checador'))

        modalidad_reg = current_user.modalidad_trabajo or 'presencial'
        if sin_ubicacion:
            modalidad_reg = f'{modalidad_reg}|sin_ubicacion'

        # ------------------------------------------------------------------
        # REGISTRAR ENTRADA
        # ------------------------------------------------------------------
        if accion == 'entrada':
            if not turno_hoy:
                flash('No tienes un turno asignado. Solicita a RH o al administrador que te asignen un turno.', 'danger')
                return redirect(url_for('main.checador'))

            if asistencia_activa and asistencia_activa.hora_entrada_utc:
                flash('Ya registraste tu entrada el día de hoy.', 'warning')
                return redirect(url_for('main.checador'))

            if asistencia_activa and asistencia_activa.requiere_desbloqueo:
                flash(
                    'Tu entrada de hoy está bloqueada por llegada fuera de límite. Solicita desbloqueo a tu jefe directo o RH.',
                    'danger'
                )
                return redirect(url_for('main.checador'))

            dt_oficial = datetime.combine(hoy_local, turno_hoy.hora_entrada_oficial, tzinfo=tz)
            diff_segundos = (ahora_dt - dt_oficial).total_seconds()

            ya_desbloqueado = bool(asistencia_activa and asistencia_activa.desbloqueado_por_id)

            if turno_hoy.tipo_horario == 'flexible':
                estatus_ent = 'A tiempo'
                min_retardo = 0
            elif diff_segundos <= turno_hoy.minutos_tolerancia * 60:
                estatus_ent = 'A tiempo'
                min_retardo = 0
            elif diff_segundos <= turno_hoy.minutos_retardo_menor * 60:
                estatus_ent = 'Retardo menor'
                min_retardo = max(1, int((diff_segundos + 59) // 60))
            elif diff_segundos <= turno_hoy.minutos_retardo_mayor * 60:
                estatus_ent = 'Retardo mayor'
                min_retardo = max(1, int((diff_segundos + 59) // 60))
            elif diff_segundos <= turno_hoy.minutos_bloqueo_falta * 60:
                estatus_ent = 'Retardo mayor'
                min_retardo = max(1, int((diff_segundos + 59) // 60))
            else:
                min_retardo = max(1, int((diff_segundos + 59) // 60))
                if not ya_desbloqueado:
                    if not asistencia_activa:
                        asistencia_activa = Asistencia(
                            user_id=current_user.id,
                            turno_id=turno_hoy.id,
                            fecha_laboral=hoy_local
                        )
                        db.session.add(asistencia_activa)

                    asistencia_activa.turno_id = turno_hoy.id
                    asistencia_activa.estatus_entrada = 'Falta por retardo'
                    asistencia_activa.minutos_retardo = min_retardo
                    asistencia_activa.requiere_desbloqueo = True
                    asistencia_activa.ip_entrada = ip_actual
                    asistencia_activa.lat_entrada = lat
                    asistencia_activa.lng_entrada = lng
                    asistencia_activa.precision_geo_entrada = precision
                    asistencia_activa.modalidad_dia = modalidad_reg
                    db.session.flush()

                    registrar_auditoria(
                        tabla='asistencias',
                        registro_id=asistencia_activa.id,
                        accion='CREATE',
                        motivo=f'Bloqueo automático por llegada tardía ({min_retardo} min)',
                        despues={'estatus_entrada': 'Falta por retardo', 'requiere_desbloqueo': True}
                    )
                    db.session.commit()
                    flash(
                        f'Superaste el límite máximo de {turno_hoy.minutos_bloqueo_falta} minutos ({min_retardo} min tarde). Se registró falta y bloqueo; solicita autorización a tu jefe directo o RH.',
                        'danger'
                    )
                    return redirect(url_for('main.checador'))
                else:
                    estatus_ent = 'Retardo mayor'

            if not asistencia_activa:
                asistencia_activa = Asistencia(
                    user_id=current_user.id,
                    turno_id=turno_hoy.id,
                    fecha_laboral=hoy_local
                )
                db.session.add(asistencia_activa)

            asistencia_activa.turno_id = turno_hoy.id
            asistencia_activa.hora_entrada_utc = utc_now()
            asistencia_activa.ip_entrada = ip_actual
            asistencia_activa.lat_entrada = lat
            asistencia_activa.lng_entrada = lng
            asistencia_activa.precision_geo_entrada = precision
            asistencia_activa.modalidad_dia = modalidad_reg
            asistencia_activa.estatus_entrada = estatus_ent
            asistencia_activa.minutos_retardo = min_retardo
            asistencia_activa.requiere_desbloqueo = False
            db.session.flush()

            registrar_auditoria(
                tabla='asistencias',
                registro_id=asistencia_activa.id,
                accion='CREATE',
                motivo='Registro diario de entrada del empleado',
                despues={
                    'fecha_laboral': str(hoy_local),
                    'estatus_entrada': estatus_ent,
                    'minutos_retardo': min_retardo,
                    'modalidad': modalidad_reg
                }
            )
            db.session.commit()

            aviso_geo = ' (Aviso: sin ubicación verificada).' if sin_ubicacion else '.'
            flash(f'Entrada registrada a las {ahora_dt.strftime("%H:%M:%S")} — Estatus: {estatus_ent}{aviso_geo}', 'success')
            return redirect(url_for('main.checador'))

        # ------------------------------------------------------------------
        # REGISTRAR SALIDA
        # ------------------------------------------------------------------
        elif accion == 'salida':
            if not asistencia_activa or not asistencia_activa.hora_entrada_utc:
                flash('Primero debes registrar tu entrada antes de registrar la salida.', 'danger')
                return redirect(url_for('main.checador'))

            if asistencia_activa.hora_salida_utc:
                flash('Ya registraste tu salida para esta jornada.', 'warning')
                return redirect(url_for('main.checador'))

            salida_utc = utc_now()
            asistencia_activa.hora_salida_utc = salida_utc
            asistencia_activa.ip_salida = ip_actual
            asistencia_activa.lat_salida = lat
            asistencia_activa.lng_salida = lng
            asistencia_activa.precision_geo_salida = precision

            turno_ref = asistencia_activa.turno or turno_hoy
            total_min = max(0, int((salida_utc - asistencia_activa.hora_entrada_utc).total_seconds() // 60))
            comida_min = _calcular_comida_turno(turno_ref)

            if comida_min > 0 and total_min > 300:
                efectivo_min = max(0, total_min - comida_min)
            else:
                efectivo_min = total_min

            esperados_min = int(round(turno_ref.horas_jornada_esperadas * 60)) if turno_ref else 480

            asistencia_activa.minutos_trabajados_totales = total_min
            asistencia_activa.minutos_tiempo_efectivo = efectivo_min

            if efectivo_min < esperados_min:
                asistencia_activa.estatus_salida = 'Salida anticipada'
                asistencia_activa.minutos_faltantes = esperados_min - efectivo_min
                asistencia_activa.minutos_extra_autorizados = 0
                asistencia_activa.minutos_permanencia_no_autorizada = 0
            else:
                asistencia_activa.estatus_salida = 'Completa'
                asistencia_activa.minutos_faltantes = 0

                excedente_min = efectivo_min - esperados_min
                if excedente_min > 0 and current_user.aplica_horas_extra:
                    auth_extra = AutorizacionHorasExtra.query.filter_by(
                        user_id=current_user.id,
                        fecha=asistencia_activa.fecha_laboral,
                        estatus='Aprobada'
                    ).first()

                    if auth_extra:
                        max_aut_min = int(round(auth_extra.horas_solicitadas * 60))
                        asistencia_activa.minutos_extra_autorizados = min(excedente_min, max_aut_min)
                        asistencia_activa.minutos_permanencia_no_autorizada = max(0, excedente_min - max_aut_min)
                    else:
                        asistencia_activa.minutos_extra_autorizados = 0
                        asistencia_activa.minutos_permanencia_no_autorizada = excedente_min
                else:
                    asistencia_activa.minutos_extra_autorizados = 0
                    asistencia_activa.minutos_permanencia_no_autorizada = excedente_min if excedente_min > 0 else 0

            registrar_auditoria(
                tabla='asistencias',
                registro_id=asistencia_activa.id,
                accion='UPDATE',
                motivo='Registro diario de salida del empleado',
                despues={
                    'estatus_salida': asistencia_activa.estatus_salida,
                    'minutos_efectivos': efectivo_min,
                    'minutos_faltantes': asistencia_activa.minutos_faltantes
                }
            )
            db.session.commit()

            flash(
                f'Salida registrada a las {ahora_dt.strftime("%H:%M:%S")} — Estatus: {asistencia_activa.estatus_salida}.',
                'success'
            )
            return redirect(url_for('main.checador'))

    ultimos = Asistencia.query.filter_by(user_id=current_user.id).order_by(
        Asistencia.fecha_laboral.desc()
    ).limit(10).all()

    for r in ultimos:
        r.entrada_local = utc_a_local(r.hora_entrada_utc, zona)
        r.salida_local = utc_a_local(r.hora_salida_utc, zona)

    entrada_hoy_local = utc_a_local(asistencia_activa.hora_entrada_utc, zona) if asistencia_activa else None
    salida_hoy_local = utc_a_local(asistencia_activa.hora_salida_utc, zona) if asistencia_activa else None

    return render_template(
        'main/checador.html',
        title='Checador de asistencia',
        ahora_iso=ahora_dt.strftime('%Y-%m-%dT%H:%M:%S'),
        zona_horaria=zona,
        turno_hoy=turno_hoy,
        festivo_hoy=festivo_hoy,
        es_dia_laboral_turno=es_dia_laboral_turno,
        asistencia_activa=asistencia_activa,
        entrada_hoy_local=entrada_hoy_local,
        salida_hoy_local=salida_hoy_local,
        olvido_salida_ayer=olvido_salida_ayer,
        requiere_geo=requiere_geo,
        politica=politica,
        ultimos=ultimos
    )


# ==============================================================================
# 2. MI HISTORIAL DE ASISTENCIAS (EMPLEADO)
# ==============================================================================

@bp.route('/asistencia/historial')
@login_required
def mi_asistencia():
    if current_user.rol == 'cliente':
        return redirect(url_for('main.cliente_dashboard'))

    zona = current_user.zona_horaria or 'America/Mexico_City'
    hoy_local = ahora_local(zona).date()

    fecha_inicio_str = request.args.get('fecha_inicio', '')
    fecha_fin_str = request.args.get('fecha_fin', '')

    if not fecha_inicio_str and not fecha_fin_str:
        inicio_mes = hoy_local.replace(day=1)
        fecha_inicio_str = inicio_mes.strftime('%Y-%m-%d')
        fecha_fin_str = hoy_local.strftime('%Y-%m-%d')

    query = Asistencia.query.filter_by(user_id=current_user.id)

    if fecha_inicio_str:
        try:
            f_ini = datetime.strptime(fecha_inicio_str, '%Y-%m-%d').date()
            query = query.filter(Asistencia.fecha_laboral >= f_ini)
        except ValueError:
            pass

    if fecha_fin_str:
        try:
            f_fin = datetime.strptime(fecha_fin_str, '%Y-%m-%d').date()
            query = query.filter(Asistencia.fecha_laboral <= f_fin)
        except ValueError:
            pass

    registros = query.order_by(Asistencia.fecha_laboral.desc()).all()

    resumen = {
        'a_tiempo': 0,
        'retardo_menor': 0,
        'retardo_mayor': 0,
        'faltas': 0,
        'horas_efectivas': 0.0
    }

    for r in registros:
        r.entrada_local = utc_a_local(r.hora_entrada_utc, zona)
        r.salida_local = utc_a_local(r.hora_salida_utc, zona)
        if r.estatus_entrada == 'A tiempo':
            resumen['a_tiempo'] += 1
        elif r.estatus_entrada == 'Retardo menor':
            resumen['retardo_menor'] += 1
        elif r.estatus_entrada == 'Retardo mayor':
            resumen['retardo_mayor'] += 1
        elif r.estatus_entrada in ('Falta', 'Falta por retardo'):
            resumen['faltas'] += 1
        resumen['horas_efectivas'] += round((r.minutos_tiempo_efectivo or 0) / 60.0, 2)

    resumen['horas_efectivas'] = round(resumen['horas_efectivas'], 2)

    return render_template(
        'main/mi_asistencia.html',
        title='Mi historial de asistencias',
        registros=registros,
        resumen=resumen,
        fecha_inicio=fecha_inicio_str,
        fecha_fin=fecha_fin_str,
        zona_horaria=zona
    )