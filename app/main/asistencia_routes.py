from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from flask import render_template, redirect, url_for, flash, request
from flask_login import login_required, current_user
from app import db
from app.main import bp
from app.models import (
    Asistencia, AsignacionTurno, PoliticaAsistencia,
    DiaFestivo, AusenciaProgramada, AutorizacionHorasExtra
)
from app.utils import (
    utc_now, utc_a_local, ahora_local,
    obtener_ip_cliente, registrar_auditoria
)

MINUTOS_ANTES_ENTRADA = 15
MINUTOS_DESPUES_SALIDA_A_TIEMPO = 10


def _obtener_turno_para_fecha(user_id, fecha):
    asig = AsignacionTurno.query.filter(
        AsignacionTurno.user_id == user_id,
        AsignacionTurno.fecha_inicio <= fecha,
        db.or_(AsignacionTurno.fecha_fin.is_(None), AsignacionTurno.fecha_fin >= fecha)
    ).order_by(AsignacionTurno.fecha_inicio.desc(), AsignacionTurno.id.desc()).first()
    return asig.turno if (asig and asig.turno) else None


def _obtener_ausencia_para_fecha(user_id, fecha):
    return AusenciaProgramada.query.filter(
        AusenciaProgramada.user_id == user_id,
        AusenciaProgramada.fecha_inicio <= fecha,
        AusenciaProgramada.fecha_fin >= fecha
    ).order_by(AusenciaProgramada.id.desc()).first()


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


def _fechas_oficiales_turno(fecha_laboral, turno, tz):
    dt_ent = datetime.combine(fecha_laboral, turno.hora_entrada_oficial, tzinfo=tz)
    if turno.hora_salida_oficial <= turno.hora_entrada_oficial:
        dt_sal = datetime.combine(fecha_laboral + timedelta(days=1), turno.hora_salida_oficial, tzinfo=tz)
    else:
        dt_sal = datetime.combine(fecha_laboral, turno.hora_salida_oficial, tzinfo=tz)
    return dt_ent, dt_sal


def _buscar_asistencia_abierta(user, hoy_local):
    asist_hoy = Asistencia.query.filter_by(user_id=user.id, fecha_laboral=hoy_local).first()
    if asist_hoy:
        return asist_hoy, False

    ayer = hoy_local - timedelta(days=1)
    asist_ayer = Asistencia.query.filter_by(user_id=user.id, fecha_laboral=ayer).first()
    if asist_ayer and asist_ayer.hora_entrada_utc and not asist_ayer.hora_salida_utc and asist_ayer.estatus_salida != 'Inasistencia':
        turno_ayer = asist_ayer.turno or _obtener_turno_para_fecha(user.id, ayer)
        if turno_ayer and turno_ayer.hora_salida_oficial <= turno_ayer.hora_entrada_oficial:
            return asist_ayer, False
        return None, True

    return None, False


# ==============================================================================
# 1. CHECADOR DE ASISTENCIA (ENTRADA, SALIDA Y AUSENCIAS)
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
    ausencia_hoy = _obtener_ausencia_para_fecha(current_user.id, hoy_local)
    asistencia_activa, olvido_salida_ayer = _buscar_asistencia_abierta(current_user, hoy_local)

    turno_vigente_hoy = _obtener_turno_para_fecha(current_user.id, hoy_local)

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

    ventana_entrada_abierta = True
    hora_apertura_entrada = None
    salida_inhabilitada_por_tiempo = False
    hora_limite_salida = None

    if turno_hoy and not ausencia_hoy:
        ref_fecha = asistencia_activa.fecha_laboral if asistencia_activa else hoy_local
        dt_ent_oficial, dt_sal_oficial = _fechas_oficiales_turno(ref_fecha, turno_hoy, tz)

        if turno_hoy.tipo_horario != 'flexible' and (not asistencia_activa or not asistencia_activa.hora_entrada_utc):
            dt_abre_entrada = dt_ent_oficial - timedelta(minutes=MINUTOS_ANTES_ENTRADA)
            if ahora_dt < dt_abre_entrada:
                ventana_entrada_abierta = False
                hora_apertura_entrada = dt_abre_entrada.strftime('%H:%M')

        if asistencia_activa and asistencia_activa.hora_entrada_utc and not asistencia_activa.hora_salida_utc:
            if turno_hoy.tipo_horario != 'flexible':
                auth_extra = AutorizacionHorasExtra.query.filter_by(
                    user_id=current_user.id,
                    fecha=asistencia_activa.fecha_laboral,
                    estatus='Aprobada'
                ).first()
                extra_seg = int(auth_extra.horas_solicitadas * 3600) if auth_extra else 0
                dt_limite_sal = dt_sal_oficial + timedelta(seconds=extra_seg + MINUTOS_DESPUES_SALIDA_A_TIEMPO * 60)
                hora_limite_salida = dt_limite_sal.strftime('%H:%M')

                if ahora_dt > dt_limite_sal:
                    salida_inhabilitada_por_tiempo = True
                    if asistencia_activa.estatus_salida != 'Inasistencia':
                        asistencia_activa.estatus_salida = 'Inasistencia'
                        registrar_auditoria(
                            tabla='asistencias',
                            registro_id=asistencia_activa.id,
                            accion='UPDATE',
                            motivo='Salida excedió los 10 minutos posteriores al término de jornada; asignada Inasistencia automática',
                            despues={'estatus_salida': 'Inasistencia'}
                        )
                        db.session.commit()

    if request.method == 'POST':
        accion = request.form.get('accion', '')

        if ausencia_hoy:
            flash(
                f'Tienes registrada una ausencia por "{ausencia_hoy.tipo}". No corresponde registrar asistencia hoy.',
                'danger'
            )
            return redirect(url_for('main.checador'))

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

        if accion == 'entrada':
            if not turno_hoy:
                flash('No tienes un turno asignado. Solicita a RH o al administrador que te asignen un turno.', 'danger')
                return redirect(url_for('main.checador'))

            if not ventana_entrada_abierta:
                flash(
                    f'Aún es muy temprano. Puedes registrar entrada desde {MINUTOS_ANTES_ENTRADA} minutos antes ({hora_apertura_entrada}).',
                    'warning'
                )
                return redirect(url_for('main.checador'))

            if asistencia_activa and asistencia_activa.hora_entrada_utc:
                flash('Ya registraste tu entrada el día de hoy.', 'warning')
                return redirect(url_for('main.checador'))

            if asistencia_activa and asistencia_activa.requiere_desbloqueo:
                flash(
                    'Tu entrada de hoy está marcada como Inasistencia y bloqueada por llegada fuera de límite. Solicita desbloqueo a tu jefe directo o RH.',
                    'danger'
                )
                return redirect(url_for('main.checador'))

            dt_oficial, _ = _fechas_oficiales_turno(hoy_local, turno_hoy, tz)
            diff_segundos = (ahora_dt - dt_oficial).total_seconds()
            ya_desbloqueado = bool(asistencia_activa and asistencia_activa.desbloqueado_por_id)

            tol_seg = turno_hoy.minutos_tolerancia * 60
            lim_seg = turno_hoy.minutos_bloqueo_falta * 60

            if turno_hoy.tipo_horario == 'flexible':
                estatus_ent = 'A tiempo'
                min_retardo = 0
            elif diff_segundos <= tol_seg:
                estatus_ent = 'A tiempo'
                min_retardo = 0
            elif diff_segundos <= lim_seg:
                estatus_ent = 'Retardo'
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
                    asistencia_activa.estatus_entrada = 'Inasistencia'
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
                        motivo=f'Inasistencia automática y bloqueo por llegada posterior al minuto {turno_hoy.minutos_bloqueo_falta} ({min_retardo} min)',
                        despues={'estatus_entrada': 'Inasistencia', 'requiere_desbloqueo': True}
                    )
                    db.session.commit()
                    flash(
                        f'Registro posterior al minuto {turno_hoy.minutos_bloqueo_falta} ({min_retardo} min). Se asignó estatus "Inasistencia" y se bloqueó la entrada; solicita autorización a tu jefe directo o RH.',
                        'danger'
                    )
                    return redirect(url_for('main.checador'))
                else:
                    estatus_ent = 'Retardo'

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

        elif accion == 'salida':
            if not asistencia_activa or not asistencia_activa.hora_entrada_utc:
                flash('Primero debes registrar tu entrada antes de registrar la salida.', 'danger')
                return redirect(url_for('main.checador'))

            if asistencia_activa.hora_salida_utc:
                flash('Ya registraste tu salida para esta jornada.', 'warning')
                return redirect(url_for('main.checador'))

            if salida_inhabilitada_por_tiempo or asistencia_activa.estatus_salida == 'Inasistencia':
                flash(
                    f'Excediste los {MINUTOS_DESPUES_SALIDA_A_TIEMPO} minutos posteriores a tu hora de salida ({hora_limite_salida}). La salida quedó inhabilitada con estatus "Inasistencia".',
                    'danger'
                )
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

            if turno_ref and turno_ref.tipo_horario == 'flexible':
                cumplio_jornada = efectivo_min >= esperados_min
            else:
                _, dt_sal_oficial = _fechas_oficiales_turno(asistencia_activa.fecha_laboral, turno_ref, tz)
                cumplio_jornada = ahora_dt >= dt_sal_oficial

            if not cumplio_jornada:
                asistencia_activa.estatus_salida = 'Salida anticipada'
                asistencia_activa.minutos_faltantes = max(0, esperados_min - efectivo_min)
                asistencia_activa.minutos_extra_autorizados = 0
                asistencia_activa.minutos_permanencia_no_autorizada = 0
            else:
                asistencia_activa.estatus_salida = 'A tiempo'
                asistencia_activa.minutos_faltantes = 0

                excedente_min = max(0, efectivo_min - esperados_min)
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
                    asistencia_activa.minutos_permanencia_no_autorizada = excedente_min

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
        ausencia_hoy=ausencia_hoy,
        festivo_hoy=festivo_hoy,
        es_dia_laboral_turno=es_dia_laboral_turno,
        asistencia_activa=asistencia_activa,
        entrada_hoy_local=entrada_hoy_local,
        salida_hoy_local=salida_hoy_local,
        olvido_salida_ayer=olvido_salida_ayer,
        ventana_entrada_abierta=ventana_entrada_abierta,
        hora_apertura_entrada=hora_apertura_entrada,
        salida_inhabilitada_por_tiempo=salida_inhabilitada_por_tiempo,
        hora_limite_salida=hora_limite_salida,
        requiere_geo=requiere_geo,
        politica=politica,
        ultimos=ultimos
    )


# ==============================================================================
# 2. MI HISTORIAL DE ASISTENCIAS (CON CONCEPTOS DE AUSENCIA)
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

    try:
        f_ini = datetime.strptime(fecha_inicio_str, '%Y-%m-%d').date() if fecha_inicio_str else hoy_local.replace(day=1)
    except ValueError:
        f_ini = hoy_local.replace(day=1)

    try:
        f_fin = datetime.strptime(fecha_fin_str, '%Y-%m-%d').date() if fecha_fin_str else hoy_local
    except ValueError:
        f_fin = hoy_local

    registros_db = Asistencia.query.filter(
        Asistencia.user_id == current_user.id,
        Asistencia.fecha_laboral >= f_ini,
        Asistencia.fecha_laboral <= f_fin
    ).all()

    fechas_con_asistencia = {r.fecha_laboral for r in registros_db}

    ausencias_rango = AusenciaProgramada.query.filter(
        AusenciaProgramada.user_id == current_user.id,
        AusenciaProgramada.fecha_inicio <= f_fin,
        AusenciaProgramada.fecha_fin >= f_ini
    ).all()

    registros = []
    resumen = {
        'a_tiempo': 0,
        'retardos': 0,
        'inasistencias': 0,
        'ausencias_justificadas': 0,
        'horas_efectivas': 0.0
    }

    for r in registros_db:
        r.entrada_local = utc_a_local(r.hora_entrada_utc, zona)
        r.salida_local = utc_a_local(r.hora_salida_utc, zona)
        r.es_ausencia = False

        if r.estatus_entrada == 'A tiempo' and r.estatus_salida != 'Inasistencia':
            resumen['a_tiempo'] += 1
        elif 'Retardo' in (r.estatus_entrada or ''):
            resumen['retardos'] += 1

        if r.estatus_entrada in ('Falta', 'Falta por retardo', 'Inasistencia') or r.estatus_salida == 'Inasistencia':
            resumen['inasistencias'] += 1

        resumen['horas_efectivas'] += round((r.minutos_tiempo_efectivo or 0) / 60.0, 2)
        registros.append(r)

    class _FilaAusencia:
        def __init__(self, fecha, aus):
            self.fecha_laboral = fecha
            self.turno = None
            self.entrada_local = None
            self.salida_local = None
            self.estatus_entrada = aus.tipo
            self.estatus_salida = 'Ausencia autorizada'
            self.minutos_retardo = 0
            self.minutos_tiempo_efectivo = 0
            self.minutos_faltantes = 0
            self.lat_entrada = None
            self.lng_entrada = None
            self.modalidad_dia = aus.motivo or 'Sin asistencia requerida'
            self.es_ausencia = True

    for aus in ausencias_rango:
        dia = max(f_ini, aus.fecha_inicio)
        fin = min(f_fin, aus.fecha_fin)
        while dia <= fin:
            if dia not in fechas_con_asistencia:
                registros.append(_FilaAusencia(dia, aus))
                resumen['ausencias_justificadas'] += 1
            dia += timedelta(days=1)

    registros = sorted(registros, key=lambda x: x.fecha_laboral, reverse=True)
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