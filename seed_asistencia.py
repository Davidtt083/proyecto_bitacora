from datetime import time, date
from app import create_app, db
from app.models import Turno, PoliticaAsistencia, DiaFestivo

app = create_app()

with app.app_context():
    # 1. Turno diurno estándar por defecto
    if not Turno.query.filter_by(nombre='Diurno Estándar (09:00 - 18:00)').first():
        turno_base = Turno(
            nombre='Diurno Estándar (09:00 - 18:00)',
            tipo_jornada='diurna',
            tipo_horario='fijo',
            hora_entrada_oficial=time(9, 0),
            hora_salida_oficial=time(18, 0),
            horas_jornada_esperadas=8.0,
            minutos_tolerancia=10,
            minutos_retardo_menor=20,
            minutos_retardo_mayor=30,
            minutos_bloqueo_falta=45,
            dias_laborales='1,2,3,4,5',
            activo=True
        )
        db.session.add(turno_base)
        print("✅ Turno base creado.")

    # 2. Política general de asistencia por defecto
    if not PoliticaAsistencia.query.filter_by(empresa='GENERAL').first():
        politica = PoliticaAsistencia(
            empresa='GENERAL',
            umbral_retardos_falta=3,
            periodo_acumulacion='mes_calendario',
            bloquear_entrada_sin_geo=False,
            solo_admin_autoriza_triples=False
        )
        db.session.add(politica)
        print("✅ Política general creada.")

    # 3. Días festivos oficiales Art. 74 LFT México (2026 - 2027)
    festivos = [
        (date(2026, 1, 1), 'Año Nuevo'),
        (date(2026, 2, 2), 'Día de la Constitución (primer lunes de febrero)'),
        (date(2026, 3, 16), 'Natalicio de Benito Juárez (tercer lunes de marzo)'),
        (date(2026, 5, 1), 'Día del Trabajo'),
        (date(2026, 9, 16), 'Día de la Independencia'),
        (date(2026, 11, 16), 'Revolución Mexicana (tercer lunes de noviembre)'),
        (date(2026, 12, 25), 'Navidad'),
        (date(2027, 1, 1), 'Año Nuevo'),
        (date(2027, 2, 1), 'Día de la Constitución (primer lunes de febrero)'),
        (date(2027, 3, 15), 'Natalicio de Benito Juárez (tercer lunes de marzo)'),
        (date(2027, 5, 1), 'Día del Trabajo'),
        (date(2027, 9, 16), 'Día de la Independencia'),
        (date(2027, 11, 15), 'Revolución Mexicana (tercer lunes de noviembre)'),
        (date(2027, 12, 25), 'Navidad'),
    ]

    agregados = 0
    for fecha_f, desc in festivos:
        if not DiaFestivo.query.filter_by(fecha=fecha_f).first():
            db.session.add(DiaFestivo(fecha=fecha_f, descripcion=desc, es_oficial_lft=True))
            agregados += 1
    print(f"✅ Días festivos LFT registrados: {agregados}")

    db.session.commit()
    print("🎉 Carga inicial completada.")