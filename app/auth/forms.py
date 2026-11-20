from flask_wtf import FlaskForm
from wtforms import StringField, PasswordField, SubmitField, SelectField, BooleanField, DateField
from wtforms.validators import DataRequired, Email, EqualTo, ValidationError, Optional
from app.models import User

ZONAS_HORARIAS_MX = [
    ('America/Mexico_City', 'Centro / CDMX (America/Mexico_City)'),
    ('America/Monterrey', 'Noreste / Monterrey (America/Monterrey)'),
    ('America/Cancun', 'Sureste / Cancún (America/Cancun)'),
    ('America/Hermosillo', 'Sonora / Hermosillo (America/Hermosillo)'),
    ('America/Mazatlan', 'Pacífico / Mazatlán (America/Mazatlan)'),
    ('America/Chihuahua', 'Chihuahua (America/Chihuahua)'),
    ('America/Tijuana', 'Noroeste / Tijuana (America/Tijuana)'),
]


class LoginForm(FlaskForm):
    email = StringField('Correo electrónico', validators=[DataRequired(), Email()])
    password = PasswordField('Contraseña', validators=[DataRequired()])
    submit = SubmitField('Iniciar sesión')


class RegistrationForm(FlaskForm):
    nombre = StringField('Nombre completo', validators=[DataRequired()])
    email = StringField('Correo electrónico', validators=[DataRequired(), Email()])
    telefono = StringField('Número telefónico', validators=[DataRequired()])
    password = PasswordField('Contraseña', validators=[DataRequired()])
    password_confirm = PasswordField(
        'Confirmar contraseña',
        validators=[DataRequired(), EqualTo('password', message='Las contraseñas no coinciden')]
    )

    empresa = SelectField('Empresa cliente', choices=[
        ('', '--- Seleccione una empresa ---'),
        ('Hyphametrics', 'Hyphametrics'),
        ('Qualis', 'Qualis'),
        ('Grupo Fórmula', 'Grupo Fórmula'),
        ('Empresa C', 'Empresa C'),
        ('Empresa D', 'Empresa D'),
        ('Independiente', 'Trabajador independiente'),
        ('Administración', 'Administración / staff interno')
    ], validators=[DataRequired()])

    empresa_origen = SelectField('Empresa origen', choices=[
        ('', '--- Seleccione una empresa ---'),
        ('Krolls', 'Krolls'),
        ('PROGREDI', 'PROGREDI'),
    ], validators=[DataRequired()])

    rol = SelectField('Rol en el sistema', choices=[
        ('usuario', 'Empleado / consultor'),
        ('jefe', 'Jefe directo / supervisor'),
        ('rh', 'Recursos humanos (RH)'),
        ('cliente', 'Cliente (solo ve su empresa)'),
        ('admin', 'Administrador maestro')
    ], default='usuario', validators=[DataRequired()])

    jefe_id = SelectField('Jefe directo en sistema (supervisor)', coerce=int, default=0, validators=[Optional()])
    jefe_directo = StringField('A quién reporta (texto para bitácoras)', validators=[Optional()])
    puesto = StringField('Puesto / cargo', validators=[DataRequired()])
    cargo_jefe = StringField('Cargo de jefe directo', validators=[Optional()])
    proyecto_actual = StringField('Proyecto', validators=[Optional()])

    turno_id = SelectField('Turno asignado inicial', coerce=int, default=0, validators=[Optional()])
    zona_horaria = SelectField('Zona horaria del empleado', choices=ZONAS_HORARIAS_MX,
                               default='America/Mexico_City', validators=[DataRequired()])
    modalidad_trabajo = SelectField('Modalidad de trabajo', choices=[
        ('presencial', 'Presencial (oficina)'),
        ('home_office', 'Home office'),
        ('campo', 'Trabajo en campo'),
        ('hibrido', 'Híbrido')
    ], default='presencial', validators=[DataRequired()])
    aplica_horas_extra = BooleanField('Aplica cálculo de horas extra (LFT)', default=True)
    fecha_ingreso = DateField('Fecha de ingreso', format='%Y-%m-%d', validators=[Optional()])

    status = SelectField('Estado del usuario', choices=[
        ('1', 'Vigente'),
        ('0', 'No vigente')
    ], default='1', validators=[DataRequired()])

    submit = SubmitField('Registrar')

    def validate_email(self, email):
        user = User.query.filter_by(email=email.data.strip().lower()).first()
        if user:
            raise ValidationError('Este correo ya está registrado.')