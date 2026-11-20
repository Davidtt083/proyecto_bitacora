from flask_wtf import FlaskForm
from wtforms import (
    StringField, TextAreaField, SubmitField, SelectField,
    PasswordField, BooleanField, DateField
)
from wtforms.validators import DataRequired, Email, Optional, Length, EqualTo
from app.auth.forms import ZONAS_HORARIAS_MX


class BitacoraForm(FlaskForm):
    nombre_completo = StringField('Nombre completo', validators=[DataRequired(), Length(max=100)])
    empresa = SelectField('Empresa cliente', choices=[
        ('Hyphametrics', 'Hyphametrics'),
        ('Qualis', 'Qualis'),
        ('Grupo Fórmula', 'Grupo Fórmula'),
        ('Empresa C', 'Empresa C'),
        ('Empresa D', 'Empresa D'),
        ('Independiente', 'Trabajador independiente'),
        ('Administración', 'Administración / staff interno')
    ], validators=[DataRequired()])
    puesto = StringField('Puesto / cargo', validators=[DataRequired()])
    periodo_semanal = StringField('Fecha de la actividad', validators=[DataRequired()])

    nombre_jefe_inmediato = StringField('Nombre del jefe directo', validators=[DataRequired()])
    cargo_jefe_inmediato = StringField('Cargo del jefe directo', validators=[DataRequired()])

    proyecto_actual = StringField('Proyecto actual', validators=[DataRequired()])
    actividades = TextAreaField('Actividades realizadas', validators=[
        DataRequired(),
        Length(max=2700, message="Las actividades no pueden exceder los 2700 caracteres.")
    ])

    herramientas_utilizadas = StringField('Herramientas')
    status = SelectField('Estatus de la actividad', choices=[
        ('En proceso', 'En proceso'),
        ('Finalizado', 'Finalizado')
    ], validators=[DataRequired()], id="status-select")

    entregable_generado = StringField('Entregable generado')
    medio_entregable = StringField('Medio entregable (link, carpeta, correo, etc.)')
    incidencias = TextAreaField('Incidencias / observaciones (opcional)', validators=[
        Optional(),
        Length(max=600, message="Las incidencias no pueden exceder los 600 caracteres.")
    ])

    submit = SubmitField('Guardar reporte de bitácora')


class EditUserAdminForm(FlaskForm):
    nombre = StringField('Nombre completo', validators=[DataRequired()])
    email = StringField('Correo electrónico', validators=[DataRequired(), Email()])
    telefono = StringField('Número telefónico', validators=[DataRequired()])
    empresa = SelectField('Empresa cliente', choices=[
        ('Hyphametrics', 'Hyphametrics'),
        ('Qualis', 'Qualis'),
        ('Grupo Fórmula', 'Grupo Fórmula'),
        ('Empresa C', 'Empresa C'),
        ('Empresa D', 'Empresa D'),
        ('Independiente', 'Trabajador independiente'),
        ('Administración', 'Administración / staff interno')
    ], validators=[DataRequired()])
    empresa_origen = SelectField('Empresa origen', choices=[
        ('Krolls', 'Krolls'),
        ('PROGREDI', 'PROGREDI'),
    ], validators=[DataRequired()])
    puesto = StringField('Puesto / cargo', validators=[DataRequired()])
    proyecto_actual = StringField('Proyecto actual', validators=[Optional()])

    jefe_id = SelectField('Jefe directo en sistema (supervisor)', coerce=int, default=0, validators=[Optional()])
    jefe_directo = StringField('A quién reporta (texto para bitácoras)', validators=[Optional()])
    cargo_jefe = StringField('Cargo del jefe directo', validators=[Optional()])

    turno_id = SelectField('Turno vigente asignado', coerce=int, default=0, validators=[Optional()])
    zona_horaria = SelectField('Zona horaria', choices=ZONAS_HORARIAS_MX,
                               default='America/Mexico_City', validators=[DataRequired()])
    modalidad_trabajo = SelectField('Modalidad de trabajo', choices=[
        ('presencial', 'Presencial (oficina)'),
        ('home_office', 'Home office'),
        ('campo', 'Trabajo en campo'),
        ('hibrido', 'Híbrido')
    ], default='presencial', validators=[DataRequired()])
    aplica_horas_extra = BooleanField('Aplica cálculo de horas extra (LFT)', default=True)
    fecha_ingreso = DateField('Fecha de ingreso', format='%Y-%m-%d', validators=[Optional()])

    rol = SelectField('Rol en el sistema', choices=[
        ('usuario', 'Empleado / consultor'),
        ('jefe', 'Jefe directo / supervisor'),
        ('rh', 'Recursos humanos (RH)'),
        ('cliente', 'Cliente (solo ve su empresa)'),
        ('admin', 'Administrador maestro')
    ], validators=[DataRequired()])

    status = SelectField('Estado del usuario', choices=[
        ('1', 'Vigente'),
        ('0', 'No vigente (baja lógica)')
    ], validators=[DataRequired()])

    password = PasswordField('Nueva contraseña (dejar en blanco para no cambiarla)', validators=[Optional()])
    password_confirm = PasswordField('Confirmar nueva contraseña',
                                     validators=[EqualTo('password', message='Las contraseñas no coinciden')])

    submit = SubmitField('Actualizar usuario')


class EditReportAdminForm(FlaskForm):
    nombre_completo = StringField('Nombre completo', validators=[DataRequired()])
    empresa = SelectField('Empresa cliente', choices=[
        ('Hyphametrics', 'Hyphametrics'),
        ('Qualis', 'Qualis'),
        ('Grupo Fórmula', 'Grupo Fórmula'),
        ('Empresa C', 'Empresa C'),
        ('Empresa D', 'Empresa D'),
        ('Independiente', 'Trabajador independiente'),
        ('Administración', 'Administración / staff interno')
    ], validators=[DataRequired()])
    puesto = StringField('Puesto / cargo', validators=[DataRequired()])
    nombre_jefe_inmediato = StringField('Jefe directo', validators=[DataRequired()])
    cargo_jefe_inmediato = StringField('Cargo del jefe', validators=[DataRequired()])

    periodo_semanal = StringField('Fecha de la actividad (DD/MM/YYYY)', validators=[DataRequired()])

    proyecto_actual = StringField('Proyecto actual', validators=[DataRequired()])
    actividades = TextAreaField('Actividades realizadas', validators=[DataRequired()])
    herramientas_utilizadas = StringField('Herramientas utilizadas')

    status = SelectField('Estatus', choices=[
        ('En proceso', 'En proceso'),
        ('Finalizado', 'Finalizado')
    ], validators=[DataRequired()])

    entregable_generado = StringField('Entregable generado')
    medio_entregable = StringField('Medio entregable')
    incidencias = TextAreaField('Incidencias / observaciones')

    submit = SubmitField('Actualizar fila')