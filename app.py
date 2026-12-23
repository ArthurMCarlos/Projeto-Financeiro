from flask import Flask, request, jsonify, send_file, render_template_string, send_from_directory
from flask_cors import CORS
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from functools import wraps
import jwt
import pymongo
from pymongo import MongoClient
from pymongo.errors import ConnectionFailure, ServerSelectionTimeoutError, AutoReconnect
from bson import ObjectId
import os
import sys
import bank_sync
import calendar
import pytz
from datetime import datetime, timedelta, timezone
import pandas as pd
import io
import time
import threading
from reportlab.lib.pagesizes import letter, A4
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.lib import colors
import json
import hashlib
from apscheduler.schedulers.background import BackgroundScheduler

app = Flask(__name__)

# =====================================================
# CONFIGURAÇÃO SEGURA
# =====================================================

# SECRET_KEY obrigatória — falha ruidosa em produção se não configurada
_secret_key = os.environ.get('SECRET_KEY')
if not _secret_key:
    if os.environ.get('FLASK_ENV') == 'production' or os.environ.get('RENDER'):
        raise RuntimeError(
            "SECRET_KEY não configurada! "
            "Defina a variável de ambiente SECRET_KEY antes de iniciar em produção."
        )
    # Em desenvolvimento local, usa um valor fixo com aviso
    _secret_key = 'dev-only-key-NOT-for-production'
    print("⚠️  AVISO: SECRET_KEY não definida. Usando chave de desenvolvimento. NÃO use em produção!")

app.config['SECRET_KEY'] = _secret_key

# Limite de upload: 10 MB
app.config['MAX_CONTENT_LENGTH'] = 10 * 1024 * 1024

# CORS restrito às origens conhecidas
_allowed_origins = os.environ.get(
    'ALLOWED_ORIGINS',
    'https://projeto-financeiro-c8sb.onrender.com'
).split(',')
# Em desenvolvimento local, permite também localhost
if not os.environ.get('RENDER'):
    _allowed_origins += ['http://localhost:5000', 'http://127.0.0.1:5000']

CORS(app, origins=_allowed_origins, supports_credentials=True)

# Rate limiter — proteção contra força bruta
limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=[],
    storage_uri="memory://"
)

# MongoDB Configuration
MONGODB_URI = os.environ.get('MONGODB_URI')
DATABASE_NAME = os.environ.get('DATABASE_NAME', 'financial_organizer')

# =====================================================
# GERENCIADOR DE CONEXÃO COM RECONEXÃO AUTOMÁTICA
# =====================================================

class MongoDBConnectionManager:
    """
    Gerenciador de conexões MongoDB com suporte a reconexão automática,
    pooling de conexões e mecanismos de keep-alive.
    """
    
    def __init__(self):
        # O pool do PyMongo se reconecta sozinho. As coleções permanecem
        # associadas ao mesmo cliente durante toda a vida do processo.
        self.client = None
        self.db = None
        if not MONGODB_URI:
            if os.environ.get('RENDER') or os.environ.get('FLASK_ENV') == 'production':
                raise RuntimeError('Configure MONGODB_URI em produção')
            print("Banco temporário em memória para desenvolvimento")
            return
        self.client = MongoClient(
            MONGODB_URI, serverSelectionTimeoutMS=5000, socketTimeoutMS=10000,
            maxPoolSize=10, minPoolSize=1, maxIdleTimeMS=30000,
            waitQueueTimeoutMS=3000, retryWrites=True, retryReads=True,
            heartbeatFrequencyMS=5000, tls=True
        )
        self.db = self.client[DATABASE_NAME]

    def close(self):
        if self.client is not None:
            self.client.close()
            self.client = None
            self.db = None


# Inicializa o gerenciador de conexões
db_manager = MongoDBConnectionManager()

# =====================================================
# ACESSORES DE COLEÇÕES — sempre frescos após reconexão
# Nunca use variáveis globais diretas; use estas funções
# para garantir que a coleção aponta para a conexão atual.
# =====================================================

def get_db():
    return db_manager.db

def get_col(name):
    """Retorna a coleção pelo nome, ou None se sem MongoDB."""
    d = db_manager.db
    return d[name] if d is not None else None

# Mantidos para retrocompatibilidade com código legado, mas
# agora são propriedades dinâmicas via funções acima.
# NÃO adicione novas referências a estas variáveis — use get_col().
db = db_manager.db
users_collection = db.users if db is not None else None
transactions_collection = db.transactions if db is not None else None
categories_collection = db.categories if db is not None else None
incomes_collection = db.incomes if db is not None else None
budgets_collection = db.budgets if db is not None else None
accounts_collection = db.accounts if db is not None else None
goals_collection = db.goals if db is not None else None
credit_card_resets_collection = db.credit_card_resets if db is not None else None

# In-memory storage for development/fallback
memory_storage = {
    'users': [],
    'transactions': [],
    'categories': [],
    'incomes': [],
    'budgets': [],
    'accounts': [],
    'goals': [],
    'credit_card_resets': []
}

# =====================================================
# DECORATOR PARA REQUISIÇÕES COM RETRY AUTOMÁTICO
# =====================================================

def with_connection_retry(max_retries=3, delay=0.5):
    """Só repetir leituras. Repetir uma escrita inteira pode duplicar lançamentos."""
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            attempts = max_retries if request.method == 'GET' else 1
            for attempt in range(attempts):
                try:
                    return f(*args, **kwargs)
                except ConnectionFailure:
                    if attempt + 1 == attempts:
                        raise
                    time.sleep(delay * (2 ** attempt))
        return decorated_function
    return decorator


@app.errorhandler(ConnectionFailure)
def database_unavailable(error):
    return jsonify({'message': 'Banco de dados temporariamente indisponível'}), 503


# Authentication decorator
def token_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        token = request.headers.get('Authorization')

        if not token:
            return jsonify({'message': 'Token não fornecido'}), 401

        try:
            if token.startswith('Bearer '):
                token = token[7:]

            data = jwt.decode(token, app.config['SECRET_KEY'], algorithms=['HS256'])
            current_user_id = data['user_id']

            current_user = None
            if db_manager.db is not None:
                current_user = users_collection.find_one({'_id': safe_object_id(current_user_id)})
            else:
                current_user = next((u for u in memory_storage['users'] if u['_id'] == current_user_id), None)

            if not current_user:
                return jsonify({'message': 'Usuário não encontrado'}), 401

        except jwt.ExpiredSignatureError:
            return jsonify({'message': 'Token expirado'}), 401
        except jwt.InvalidTokenError:
            return jsonify({'message': 'Token inválido'}), 401

        return f(current_user, *args, **kwargs)

    return decorated

# Helper functions
def serialize_doc(doc):
    """
    Serializa documentos MongoDB para JSON.
    Trata ObjectId, datetime e estruturas aninhadas recursivamente.
    """
    if doc is None:
        return None

    if isinstance(doc, list):
        return [serialize_doc(item) for item in doc]

    if isinstance(doc, dict):
        result = {}
        for key, value in doc.items():
            if isinstance(value, ObjectId):
                result[key] = str(value)
            elif isinstance(value, datetime):
                result[key] = value.isoformat()
            elif isinstance(value, (dict, list)):
                result[key] = serialize_doc(value)  # recursão para objetos aninhados
            else:
                result[key] = value
        return result

    if isinstance(doc, ObjectId):
        return str(doc)

    if isinstance(doc, datetime):
        return doc.isoformat()

    return doc

def get_next_id():
    import uuid
    return str(uuid.uuid4())

def safe_object_id(id_str):
    """
    Converte uma string em ObjectId de forma segura.
    Lança ValueError com mensagem amigável se o formato for inválido.
    """
    try:
        return ObjectId(id_str)
    except Exception:
        raise ValueError(f"ID inválido: '{id_str}'")

def validate_password(password: str) -> str | None:
    """
    Valida a força da senha.
    Retorna mensagem de erro se inválida, None se válida.
    """
    if not password or len(password) < 8:
        return 'A senha deve ter pelo menos 8 caracteres'
    return None


def update_account_balance(user_id, account_id, amount_change):
    if not account_id or amount_change == 0:
        return

    # Arredonda para evitar acumulo de erro de ponto flutuante no banco
    amount_change = round(float(amount_change), 2)

    try:
        if db_manager.db is not None:
            # Usa $inc atômico — elimina race condition entre leitura e escrita
            accounts_collection.update_one(
                {'_id': safe_object_id(account_id), 'user_id': user_id},
                {
                    '$inc': {'balance': amount_change},
                    '$set': {'updated_at': datetime.now(timezone.utc)}
                }
            )
        else:
            account = next((a for a in memory_storage['accounts']
                           if a['_id'] == account_id and a['user_id'] == user_id), None)
            if account:
                account['balance'] = account.get('balance', 0) + amount_change
                account['updated_at'] = datetime.now(timezone.utc)

    except Exception as e:
        print(f"Erro ao atualizar saldo da conta {account_id}: {e}")
        raise


def find_account(user_id, account_id):
    if db_manager.db is not None:
        return accounts_collection.find_one({'_id': safe_object_id(account_id), 'user_id': user_id})
    return next((a for a in memory_storage['accounts']
                 if a['_id'] == account_id and a['user_id'] == user_id), None)


def account_cycle(user_id, account_id):
    if not account_id:
        return None
    account = find_account(user_id, account_id)
    if not account:
        raise ValueError('Conta não encontrada')
    return account.get('cycle_id')


def affects_balance(user_id, entry, field='account_id'):
    if entry.get('card_ref'):
        return False
    account_id = entry.get(field)
    if not account_id:
        return False
    account = find_account(user_id, account_id)
    if not account:
        return False
    if account['type'] != 'cartao':
        return True
    if account.get('cycle_id'):
        return entry.get(field + '_cycle') == account['cycle_id']
    # Histórico anterior à identificação de ciclos. Datas do Mongo são UTC.
    reset = account.get('last_reset_date')
    if not reset:
        return True
    created = entry.get('created_at')
    return bool(created and created.replace(tzinfo=timezone.utc) > reset.replace(tzinfo=timezone.utc))


def apply_entry_edit(user_id, original, changes, before, after):
    old_id = original.get('account_id')
    new_id = changes.get('account_id', old_id)
    if old_id == new_id:
        if before != after and affects_balance(user_id, original):
            update_account_balance(user_id, old_id, after - before)
        return
    if affects_balance(user_id, original):
        update_account_balance(user_id, old_id, -before)
    if new_id:
        update_account_balance(user_id, new_id, after)


def account_activity(user_id, account_id):
    def entries(name, field='account_id'):
        query = {'user_id': user_id, field: account_id}
        if db_manager.db is not None:
            return db_manager.db[name].find(query)
        return (row for row in memory_storage[name]
                if row['user_id'] == user_id and row.get(field) == account_id)

    net = sum(row.get('amount', 0) for row in entries('incomes'))
    net += sum(row.get('income', 0) - row.get('expense', 0) for row in entries('transactions'))
    net += sum(row['amount'] for row in entries('transfers', 'to_account_id'))
    net -= sum(row['amount'] for row in entries('transfers', 'from_account_id'))
    return round(net, 2)


def recalculate_account_balance(user_id, account_id):
    account = find_account(user_id, account_id)
    if not account or account['type'] == 'cartao':
        return
    net = account_activity(user_id, account_id)
    # Contas legadas não separavam o saldo inicial do saldo corrente.
    opening = account.get('initial_balance', round(account.get('balance', 0) - net, 2))
    values = {'initial_balance': opening, 'balance': round(opening + net, 2),
              'updated_at': datetime.now(timezone.utc)}
    if db_manager.db is None:
        account.update(values)
    else:
        result = accounts_collection.update_one(
            {'_id': account['_id'], 'user_id': user_id, 'balance': account.get('balance')},
            {'$set': values})
        if not result.matched_count:
            raise ValueError('Saldo alterado durante o recálculo. Tente novamente.')


BUSINESS_TZ = pytz.timezone('America/Sao_Paulo')


def business_date(value):
    # MongoDB pode devolver datas UTC sem informação explícita de fuso.
    if not isinstance(value, datetime):
        if len(str(value)) == 10:
            return datetime.fromisoformat(str(value)).date()
        value = datetime.fromisoformat(str(value))
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(BUSINESS_TZ).date()


def check_and_reset_credit_cards(user_id):
    now = datetime.now(BUSINESS_TZ)
    today = now.day
    # Número de dias do mês atual
    days_in_month = calendar.monthrange(now.year, now.month)[1]
    reset_cards = []

    try:
        if db_manager.db is not None:
            # Inclui cartões cujo closing_day é today OU cujo closing_day
            # ultrapassa o número de dias do mês (ex: dia 31 em fevereiro
            # dispara no último dia do mês). Filtra em Python após trazer
            # todos os cartões do usuário, é mais simples e legível do que
            # tentar expressar essa regra em uma query Mongo.
            all_cards = list(accounts_collection.find({'user_id': user_id, 'type': 'cartao'}))
            credit_cards = [
                c for c in all_cards
                if not c.get('hybrid_limit_at') and min(c.get('closing_day', 1), days_in_month) == today
            ]

            for card in credit_cards:
                last_reset = card.get('last_reset_date')
                if last_reset and business_date(last_reset) == now.date():
                    continue

                credit_limit = card.get('credit_limit', 0)
                old_balance = card.get('balance', 0)

                accounts_collection.update_one(
                    {'_id': card['_id']},
                    {'$set': {
                        'balance': credit_limit,
                        'cycle_id': get_next_id(),
                        'last_reset_date': datetime.now(timezone.utc),
                        'updated_at': datetime.now(timezone.utc)
                    }}
                )

                reset_record = {
                    'user_id': user_id,
                    'account_id': str(card['_id']),
                    'account_name': card.get('name', 'Cartão'),
                    'old_balance': old_balance,
                    'new_balance': credit_limit,
                    'credit_limit': credit_limit,
                    'reset_date': datetime.now(timezone.utc)
                }
                credit_card_resets_collection.insert_one(reset_record)

                reset_cards.append({
                    'id': str(card['_id']),
                    'name': card.get('name', 'Cartão'),
                    'old_balance': old_balance,
                    'new_balance': credit_limit,
                    'credit_limit': credit_limit
                })
        else:
            credit_cards = [a for a in memory_storage['accounts']
                           if a['user_id'] == user_id and
                           a['type'] == 'cartao' and
                           min(a.get('closing_day', 1), days_in_month) == today]

            for card in credit_cards:
                last_reset = card.get('last_reset_date')
                if last_reset and business_date(last_reset) == now.date():
                    continue

                credit_limit = card.get('credit_limit', 0)
                old_balance = card.get('balance', 0)

                card['balance'] = credit_limit
                card['cycle_id'] = get_next_id()
                card['last_reset_date'] = datetime.now(timezone.utc)
                card['updated_at'] = datetime.now(timezone.utc)

                reset_record = {
                    '_id': get_next_id(),
                    'user_id': user_id,
                    'account_id': card['_id'],
                    'account_name': card.get('name', 'Cartão'),
                    'old_balance': old_balance,
                    'new_balance': credit_limit,
                    'credit_limit': credit_limit,
                    'reset_date': datetime.now(timezone.utc)
                }
                memory_storage['credit_card_resets'].append(reset_record)

                reset_cards.append({
                    'id': card['_id'],
                    'name': card.get('name', 'Cartão'),
                    'old_balance': old_balance,
                    'new_balance': credit_limit,
                    'credit_limit': credit_limit
                })

    except Exception as e:
        print(f"Erro ao verificar reset de cartões: {e}")

    return reset_cards


def force_reset_credit_card(user_id, account_id):
    try:
        if db_manager.db is not None:
            card = accounts_collection.find_one({
                '_id': safe_object_id(account_id),
                'user_id': user_id,
                'type': 'cartao'
            })

            if not card:
                return None

            credit_limit = card.get('credit_limit', 0)
            old_balance = card.get('balance', 0)

            # "Resetar Limite" precisa fazer exatamente o que o nome diz:
            # devolver o limite cheio disponível (balance = credit_limit),
            # igual ao reset automático em check_and_reset_credit_cards.
            # A versão antiga recalculava balance = credit_limit - (soma de
            # TODAS as transações já lançadas nessa conta, desde sempre),
            # o que não é um reset e "inventava" valores tortos (ex: R$
            # 400,08 em vez de R$ 400,00) sempre que havia qualquer
            # transação histórica vinculada à conta.
            new_balance = round(float(credit_limit), 2)

            print(f"🔧 Reset manual de cartão: {card.get('name')}")
            print(f"   Limite: R$ {credit_limit}")
            print(f"   Saldo antigo: R$ {old_balance}")
            print(f"   Saldo novo (= limite total): R$ {new_balance}")

            accounts_collection.update_one(
                {'_id': safe_object_id(account_id)},
                {'$set': {
                    'balance': new_balance,
                    'cycle_id': get_next_id(),
                    'last_reset_date': datetime.now(timezone.utc),
                    'updated_at': datetime.now(timezone.utc)
                }}
            )

            reset_record = {
                'user_id': user_id,
                'account_id': account_id,
                'account_name': card.get('name', 'Cartão'),
                'old_balance': old_balance,
                'new_balance': new_balance,
                'credit_limit': credit_limit,
                'reset_date': datetime.now(timezone.utc),
                'manual': True
            }
            credit_card_resets_collection.insert_one(reset_record)

            return {
                'id': account_id,
                'name': card.get('name', 'Cartão'),
                'old_balance': old_balance,
                'new_balance': new_balance,
                'credit_limit': credit_limit
            }
        else:
            card = next((a for a in memory_storage['accounts']
                        if a['_id'] == account_id and
                        a['user_id'] == user_id and
                        a['type'] == 'cartao'), None)

            if not card:
                return None

            credit_limit = card.get('credit_limit', 0)
            old_balance = card.get('balance', 0)

            # Calcular o saldo correto
            new_balance = round(float(credit_limit), 2)

            card['balance'] = new_balance
            card['cycle_id'] = get_next_id()
            card['last_reset_date'] = datetime.now(timezone.utc)
            card['updated_at'] = datetime.now(timezone.utc)

            return {
                'id': account_id,
                'name': card.get('name', 'Cartão'),
                'old_balance': old_balance,
                'new_balance': new_balance,
                'credit_limit': credit_limit
            }

    except Exception as e:
        print(f"Erro ao forçar reset do cartão {account_id}: {e}")
        return None


# Routes
@app.route('/')
def index():
    db_status = db_manager.db is not None
    return render_template_string("""
    <!DOCTYPE html>
    <html lang="pt-BR">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <title>Organização Financeira - API</title>
        <link rel="stylesheet" href="/fluxy.css">
    </head>
    <body class="landing">
        <div class="container">
            <div class="header">
                <h1>Fluxy</h1>
                <p>Organização financeira</p>
            </div>

            <div class="status success">
                <h3>Sistema online</h3>
                <p>API Flask disponível</p>
                <p>Database: """ + ("MongoDB Atlas" if db_status else "Memory Storage") + """</p>
                <div style="text-align: center;">
                    <a href="/login.html" class="btn">Acessar Fluxy →</a>
                </div>
            </div>
        </div>
    </body>
    </html>
    """, db_connected=db_status)

# Authentication Routes
@app.route('/api/auth/register', methods=['POST'])
@limiter.limit("5 per minute; 20 per hour")
@with_connection_retry(max_retries=3)
def register():
    data = request.get_json()

    if not data or not all(k in data for k in ('name', 'email', 'password')):
        return jsonify({'message': 'Dados incompletos'}), 400

    # Validação de nome
    if not data['name'] or not data['name'].strip():
        return jsonify({'message': 'O nome não pode ser vazio'}), 400

    # Validação básica de email
    import re as _re
    if not _re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', data['email']):
        return jsonify({'message': 'Email inválido'}), 400

    # Validação de força de senha
    pwd_error = validate_password(data['password'])
    if pwd_error:
        return jsonify({'message': pwd_error}), 400

    if db_manager.db is not None:
        existing_user = users_collection.find_one({'email': data['email']})
    else:
        existing_user = next((u for u in memory_storage['users'] if u['email'] == data['email']), None)

    if existing_user:
        return jsonify({'message': 'Email já cadastrado'}), 409

    user_data = {
        'name': data['name'].strip(),
        'email': data['email'].lower().strip(),
        'password': generate_password_hash(data['password']),
        'created_at': datetime.now(timezone.utc)
    }


    if db_manager.db is not None:
        result = users_collection.insert_one(user_data)
        user_id = str(result.inserted_id)
    else:
        user_id = get_next_id()
        user_data['_id'] = user_id
        memory_storage['users'].append(user_data)

    default_categories = [
        {'name': 'Alimentação', 'description': 'Gastos com comida e bebidas'},
        {'name': 'Transporte', 'description': 'Combustível, transporte público, manutenção de veículo'},
        {'name': 'Moradia', 'description': 'Aluguel, contas de luz, água, internet'},
        {'name': 'Saúde', 'description': 'Medicamentos, consultas médicas, planos de saúde'},
        {'name': 'Educação', 'description': 'Cursos, livros, material escolar'},
        {'name': 'Lazer', 'description': 'Entretenimento, hobbies, viagens'},
        {'name': 'Roupas', 'description': 'Vestuário e acessórios'},
        {'name': 'Outros', 'description': 'Demais gastos não categorizados'}
    ]

    for category_info in default_categories:
        category_data = {
            'name': category_info['name'],
            'description': category_info.get('description', ''),
            'user_id': user_id,
            'created_at': datetime.now(timezone.utc)
        }

        if db_manager.db is not None:
            categories_collection.insert_one(category_data)
        else:
            category_data['_id'] = get_next_id()
            memory_storage['categories'].append(category_data)

    default_account = {
        'name': 'Conta Principal',
        'initial_balance': 0,
        'type': 'corrente',
        'balance': 0,
        'user_id': user_id,
        'created_at': datetime.now(timezone.utc)
    }

    if db_manager.db is not None:
        accounts_collection.insert_one(default_account)
    else:
        default_account['_id'] = get_next_id()
        memory_storage['accounts'].append(default_account)

    return jsonify({'message': 'Usuário cadastrado com sucesso'}), 201

@app.route('/api/auth/login', methods=['POST'])
@limiter.limit("10 per minute; 30 per hour")
@with_connection_retry(max_retries=3)
def login():
    data = request.get_json()

    if not data or not all(k in data for k in ('email', 'password')):
        return jsonify({'message': 'Email e senha são obrigatórios'}), 400

    if db_manager.db is not None:
        user = users_collection.find_one({'email': data['email']})
    else:
        user = next((u for u in memory_storage['users'] if u['email'] == data['email']), None)

    if not user or not check_password_hash(user['password'], data['password']):
        return jsonify({'message': 'Email ou senha inválidos'}), 401

    token = jwt.encode({
        'user_id': str(user['_id']),
        'exp': datetime.now(timezone.utc) + timedelta(days=7)
    }, app.config['SECRET_KEY'], algorithm='HS256')

    return jsonify({
        'token': token,
        'user': {
            'id': str(user['_id']),
            'name': user['name'],
            'email': user['email']
        }
    })


@app.route('/api/auth/refresh', methods=['POST'])
@token_required
def refresh_token(current_user):
    """Renova o token JWT sem exigir login novamente."""
    new_token = jwt.encode({
        'user_id': str(current_user['_id']),
        'exp': datetime.now(timezone.utc) + timedelta(days=7)
    }, app.config['SECRET_KEY'], algorithm='HS256')

    return jsonify({'token': new_token})

# Categories Routes
@app.route('/api/categories', methods=['GET'])
@token_required
@with_connection_retry(max_retries=3)
def get_categories(current_user):
    user_id = str(current_user['_id'])

    if db_manager.db is not None:
        categories = list(categories_collection.find({'user_id': user_id}))
    else:
        categories = [c for c in memory_storage['categories'] if c['user_id'] == user_id]

    return jsonify({'categories': serialize_doc(categories)})

CATEGORY_ICONS = ('auto', 'food', 'cart', 'car', 'home', 'health', 'book', 'play',
                  'shirt', 'grid', 'work', 'trend', 'card', 'bill', 'calendar', 'goal', 'tag')


@app.route('/api/categories', methods=['POST'])
@token_required
@with_connection_retry(max_retries=3)
def create_category(current_user):
    data = request.get_json()

    if not data or 'name' not in data:
        return jsonify({'message': 'Nome da categoria é obrigatório'}), 400

    if data.get('icon', 'auto') not in CATEGORY_ICONS:
        return jsonify({'message': 'Ícone inválido'}), 400

    user_id = str(current_user['_id'])

    if db_manager.db is not None:
        existing_category = categories_collection.find_one({
            'name': data['name'],
            'user_id': user_id
        })
    else:
        existing_category = next((c for c in memory_storage['categories']
                                if c['name'] == data['name'] and c['user_id'] == user_id), None)

    if existing_category:
        return jsonify({'message': 'Já existe uma categoria com este nome'}), 409

    category_data = {
        'icon': data.get('icon', 'auto'),
        'name': data['name'],
        'description': data.get('description', ''),
        'user_id': user_id,
        'created_at': datetime.now(timezone.utc)
    }

    if db_manager.db is not None:
        result = categories_collection.insert_one(category_data)
        category_id = str(result.inserted_id)
    else:
        category_id = get_next_id()
        category_data['_id'] = category_id
        memory_storage['categories'].append(category_data)

    return jsonify({'message': 'Categoria criada com sucesso', 'id': category_id}), 201

@app.route('/api/categories/<category_id>', methods=['PUT'])
@token_required
@with_connection_retry(max_retries=3)
def update_category(current_user, category_id):
    data = request.get_json()
    user_id = str(current_user['_id'])

    if not data:
        return jsonify({'message': 'Nenhum dado fornecido'}), 400

    if 'name' in data:
        if db_manager.db is not None:
            existing_category = categories_collection.find_one({
                'name': data['name'],
                'user_id': user_id,
                '_id': {'$ne': safe_object_id(category_id)}
            })
        else:
            existing_category = next((c for c in memory_storage['categories']
                                    if c['name'] == data['name'] and
                                       c['user_id'] == user_id and
                                       c['_id'] != category_id), None)

        if existing_category:
            return jsonify({'message': 'Já existe uma categoria com este nome'}), 409

    update_data = {}
    if data.get('icon', 'auto') not in CATEGORY_ICONS:
        return jsonify({'message': 'Ícone inválido'}), 400
    for field in ['name', 'description', 'icon']:
        if field in data:
            update_data[field] = data[field]

    update_data['updated_at'] = datetime.now(timezone.utc)

    if db_manager.db is not None:
        result = categories_collection.update_one(
            {'_id': safe_object_id(category_id), 'user_id': user_id},
            {'$set': update_data}
        )

        if result.matched_count == 0:
            return jsonify({'message': 'Categoria não encontrada'}), 404
    else:
        category = next((c for c in memory_storage['categories']
                        if c['_id'] == category_id and c['user_id'] == user_id), None)

        if not category:
            return jsonify({'message': 'Categoria não encontrada'}), 404

        category.update(update_data)

    return jsonify({'message': 'Categoria atualizada com sucesso'})

@app.route('/api/categories/<category_id>', methods=['DELETE'])
@token_required
@with_connection_retry(max_retries=3)
def delete_category(current_user, category_id):
    user_id = str(current_user['_id'])

    if db_manager.db is not None:
        transactions_using_category = transactions_collection.count_documents({
            'category_id': category_id,
            'user_id': user_id
        })
        budgets_using_category = budgets_collection.count_documents({
            'category_id': category_id,
            'user_id': user_id
        })
    else:
        transactions_using_category = len([t for t in memory_storage['transactions']
                                         if t['category_id'] == category_id and t['user_id'] == user_id])
        budgets_using_category = len([b for b in memory_storage['budgets']
                                    if b['category_id'] == category_id and b['user_id'] == user_id])

    if transactions_using_category > 0 or budgets_using_category > 0:
        return jsonify({
            'message': f'Não é possível excluir esta categoria. Ela está sendo usada em {transactions_using_category} transações e {budgets_using_category} orçamentos.'
        }), 400

    if db_manager.db is not None:
        result = categories_collection.delete_one({
            '_id': safe_object_id(category_id),
            'user_id': user_id
        })

        if result.deleted_count == 0:
            return jsonify({'message': 'Categoria não encontrada'}), 404
    else:
        category = next((c for c in memory_storage['categories']
                        if c['_id'] == category_id and c['user_id'] == user_id), None)

        if not category:
            return jsonify({'message': 'Categoria não encontrada'}), 404

        memory_storage['categories'].remove(category)

    return jsonify({'message': 'Categoria excluída com sucesso'})

# Transactions Routes
@app.route('/api/transactions', methods=['GET'])
@token_required
@with_connection_retry(max_retries=3)
def get_transactions(current_user):
    user_id = str(current_user['_id'])

    if db_manager.db is not None:
        transactions = list(transactions_collection.find({'user_id': user_id}).sort('month', -1))
    else:
        transactions = [t for t in memory_storage['transactions'] if t['user_id'] == user_id]
        transactions.sort(key=lambda x: x.get('month', ''), reverse=True)

    transactions, _, _, _ = transfer_projection(user_id, expenses=transactions)
    transactions, _ = bank_sync.expense_view(transactions, user_rows(user_id,'accounts'),
                                             user_rows(user_id,'categories'))
    return jsonify({'transactions': serialize_doc(transactions)})

@app.route('/api/transactions', methods=['POST'])
@token_required
@with_connection_retry(max_retries=3)
def create_transaction(current_user):
    data = request.get_json()

    required_fields = ['month', 'reason', 'category_id']
    if not data or not all(k in data for k in required_fields):
        return jsonify({'message': 'Dados incompletos'}), 400

    user_id = str(current_user['_id'])

    transaction_data = {
        'account_id_cycle': account_cycle(user_id, data.get('account_id')),
        'month': data['month'],
        'date': data.get('date'),
        'reason': data['reason'],
        'expense': float(data.get('expense', 0)),
        'current_value': float(data.get('current_value', 0)),
        'category_id': data['category_id'],
        'income': float(data.get('income', 0)),
        'account_id': data.get('account_id'),
        'user_id': user_id,
        'created_at': datetime.now(timezone.utc)
    }

    if db_manager.db is not None:
        result = transactions_collection.insert_one(transaction_data)
        transaction_id = str(result.inserted_id)
    else:
        transaction_id = get_next_id()
        transaction_data['_id'] = transaction_id
        memory_storage['transactions'].append(transaction_data)

    if data.get('account_id'):
        expense = float(data.get('expense', 0))
        income = float(data.get('income', 0))
        net_change = income - expense
        update_account_balance(user_id, data['account_id'], net_change)

    return jsonify({'message': 'Transação criada com sucesso', 'id': transaction_id}), 201

@app.route('/api/transactions/<transaction_id>', methods=['PUT'])
@token_required
@with_connection_retry(max_retries=3)
def update_transaction(current_user, transaction_id):
    data = request.get_json()
    user_id = str(current_user['_id'])

    # ── 1. Buscar a transação ANTES de modificar ────────────────────────────
    if db_manager.db is not None:
        original = transactions_collection.find_one(
            {'_id': safe_object_id(transaction_id), 'user_id': user_id}
        )
    else:
        original = next((t for t in memory_storage['transactions']
                        if t['_id'] == transaction_id and t['user_id'] == user_id), None)

    if not original:
        return jsonify({'message': 'Transação não encontrada'}), 404
    if original.get('card_ref'):
        if any(data.get(k, original.get(k)) != original.get(k) for k in ('account_id','expense','income','date','month')):
            return jsonify(message='Compra sincronizada. Altere somente a descrição ou categoria.'), 409

    # ── 2. Montar os dados de atualização ──────────────────────────────────
    update_data = {}
    for field in ['month', 'date', 'reason', 'expense', 'current_value', 'category_id', 'income', 'account_id']:
        if field in data:
            update_data[field] = float(data[field]) if field in ['expense', 'current_value', 'income'] else data[field]

    if 'account_id' in update_data and update_data['account_id'] != original.get('account_id'):
        update_data['account_id_cycle'] = account_cycle(user_id, update_data['account_id'])
    update_data['updated_at'] = datetime.now(timezone.utc)

    # ── 3. Aplicar atualização no banco ────────────────────────────────────
    if db_manager.db is not None:
        transactions_collection.update_one(
            {'_id': safe_object_id(transaction_id), 'user_id': user_id},
            {'$set': update_data}
        )
    else:
        stored = original
        original = stored.copy()
        stored.update(update_data)

    edited = {**original, **update_data}
    apply_entry_edit(user_id, original, update_data,
                     original.get('income', 0) - original.get('expense', 0),
                     edited.get('income', 0) - edited.get('expense', 0))

    return jsonify({'message': 'Transação atualizada com sucesso'})

@app.route('/api/transactions/<transaction_id>', methods=['DELETE'])
@token_required
@with_connection_retry(max_retries=3)
def delete_transaction(current_user, transaction_id):
    user_id = str(current_user['_id'])

    if db_manager.db is not None:
        transaction = transactions_collection.find_one({
            '_id': safe_object_id(transaction_id),
            'user_id': user_id
        })

        if not transaction:
            return jsonify({'message': 'Transação não encontrada'}), 404

        if transaction.get('card_ref'):
            return jsonify(message='Compra sincronizada protegida contra exclusão.'), 409
        if affects_balance(user_id, transaction):
            expense = transaction.get('expense', 0)
            income = transaction.get('income', 0)
            net_change = -(income - expense)
            update_account_balance(user_id, transaction['account_id'], net_change)

        result = transactions_collection.delete_one({
            '_id': safe_object_id(transaction_id),
            'user_id': user_id
        })
    else:
        transaction = next((t for t in memory_storage['transactions']
                        if t['_id'] == transaction_id and t['user_id'] == user_id), None)

        if not transaction:
            return jsonify({'message': 'Transação não encontrada'}), 404

        if affects_balance(user_id, transaction):
            expense = transaction.get('expense', 0)
            income = transaction.get('income', 0)
            net_change = -(income - expense)
            update_account_balance(user_id, transaction['account_id'], net_change)

        memory_storage['transactions'].remove(transaction)

    return jsonify({'message': 'Transação excluída com sucesso'})

# Incomes Routes
@app.route('/api/incomes', methods=['GET'])
@token_required
@with_connection_retry(max_retries=3)
def get_incomes(current_user):
    user_id = str(current_user['_id'])

    if db_manager.db is not None:
        incomes = list(incomes_collection.find({'user_id': user_id}).sort('month', -1))
    else:
        incomes = [i for i in memory_storage['incomes'] if i['user_id'] == user_id]
        incomes.sort(key=lambda x: x.get('month', ''), reverse=True)

    _, incomes, _, _ = transfer_projection(user_id, incomes=incomes)
    return jsonify({'incomes': serialize_doc(incomes)})

@app.route('/api/incomes', methods=['POST'])
@token_required
@with_connection_retry(max_retries=3)
def create_income(current_user):
    data = request.get_json()

    required_fields = ['month', 'source', 'amount']
    if not data or not all(k in data for k in required_fields):
        return jsonify({'message': 'Dados incompletos'}), 400

    user_id = str(current_user['_id'])

    income_data = {
        'account_id_cycle': account_cycle(user_id, data.get('account_id')),
        'month': data['month'],
        'date': data.get('date'),
        'source': data['source'],
        'amount': float(data['amount']),
        'account_id': data.get('account_id'),
        'user_id': user_id,
        'created_at': datetime.now(timezone.utc)
    }

    if db_manager.db is not None:
        result = incomes_collection.insert_one(income_data)
        income_id = str(result.inserted_id)
    else:
        income_id = get_next_id()
        income_data['_id'] = income_id
        memory_storage['incomes'].append(income_data)

    if data.get('account_id'):
        update_account_balance(user_id, data['account_id'], float(data['amount']))

    return jsonify({'message': 'Receita criada com sucesso', 'id': income_id}), 201

@app.route('/api/incomes/<income_id>', methods=['PUT'])
@token_required
@with_connection_retry(max_retries=3)
def update_income(current_user, income_id):
    data = request.get_json()
    user_id = str(current_user['_id'])

    # ── 1. Buscar receita original ANTES de modificar ──────────────────────
    if db_manager.db is not None:
        original = incomes_collection.find_one(
            {'_id': safe_object_id(income_id), 'user_id': user_id}
        )
    else:
        original = next((i for i in memory_storage['incomes']
                        if i['_id'] == income_id and i['user_id'] == user_id), None)

    if not original:
        return jsonify({'message': 'Receita não encontrada'}), 404

    # ── 2. Montar os dados de atualização ──────────────────────────────────
    update_data = {}
    for field in ['month', 'date', 'source', 'amount', 'account_id']:
        if field in data:
            update_data[field] = float(data[field]) if field == 'amount' else data[field]

    if 'account_id' in update_data and update_data['account_id'] != original.get('account_id'):
        update_data['account_id_cycle'] = account_cycle(user_id, update_data['account_id'])
    update_data['updated_at'] = datetime.now(timezone.utc)

    # ── 3. Persistir ───────────────────────────────────────────────────────
    if db_manager.db is not None:
        incomes_collection.update_one(
            {'_id': safe_object_id(income_id), 'user_id': user_id},
            {'$set': update_data}
        )
    else:
        stored = original
        original = stored.copy()
        stored.update(update_data)

    apply_entry_edit(user_id, original, update_data, original['amount'],
                     update_data.get('amount', original['amount']))

    return jsonify({'message': 'Receita atualizada com sucesso'})

@app.route('/api/incomes/<income_id>', methods=['DELETE'])
@token_required
@with_connection_retry(max_retries=3)
def delete_income(current_user, income_id):
    user_id = str(current_user['_id'])

    if db_manager.db is not None:
        income = incomes_collection.find_one({
            '_id': safe_object_id(income_id),
            'user_id': user_id
        })

        if not income:
            return jsonify({'message': 'Receita não encontrada'}), 404

        if affects_balance(user_id, income):
            update_account_balance(user_id, income['account_id'], -float(income.get('amount', 0)))

        result = incomes_collection.delete_one({
            '_id': safe_object_id(income_id),
            'user_id': user_id
        })
    else:
        income = next((i for i in memory_storage['incomes']
                    if i['_id'] == income_id and i['user_id'] == user_id), None)

        if not income:
            return jsonify({'message': 'Receita não encontrada'}), 404

        if affects_balance(user_id, income):
            update_account_balance(user_id, income['account_id'], -float(income.get('amount', 0)))

        memory_storage['incomes'].remove(income)

    return jsonify({'message': 'Receita excluída com sucesso'})

# Budgets Routes
@app.route('/api/budgets', methods=['GET'])
@token_required
@with_connection_retry(max_retries=3)
def get_budgets(current_user):
    user_id = str(current_user['_id'])

    if db_manager.db is not None:
        budgets = list(budgets_collection.find({'user_id': user_id}))
    else:
        budgets = [b for b in memory_storage['budgets'] if b['user_id'] == user_id]

    return jsonify({'budgets': serialize_doc(budgets)})

@app.route('/api/budgets', methods=['POST'])
@token_required
@with_connection_retry(max_retries=3)
def create_budget(current_user):
    data = request.get_json()

    required_fields = ['category_id', 'amount', 'month']
    if not data or not all(k in data for k in required_fields):
        return jsonify({'message': 'Dados incompletos'}), 400

    user_id = str(current_user['_id'])

    budget_data = {
        'category_id': data['category_id'],
        'amount': float(data['amount']),
        'month': data['month'],
        'user_id': user_id,
        'created_at': datetime.now(timezone.utc)
    }

    if db_manager.db is not None:
        result = budgets_collection.insert_one(budget_data)
        budget_id = str(result.inserted_id)
    else:
        budget_id = get_next_id()
        budget_data['_id'] = budget_id
        memory_storage['budgets'].append(budget_data)

    return jsonify({'message': 'Orçamento criado com sucesso', 'id': budget_id}), 201

@app.route('/api/budgets/<budget_id>', methods=['PUT'])
@token_required
@with_connection_retry(max_retries=3)
def update_budget(current_user, budget_id):
    data = request.get_json()
    user_id = str(current_user['_id'])

    update_data = {}
    for field in ['category_id', 'amount', 'month']:
        if field in data:
            if field == 'amount':
                update_data[field] = float(data[field])
            else:
                update_data[field] = data[field]

    update_data['updated_at'] = datetime.now(timezone.utc)

    if db_manager.db is not None:
        result = budgets_collection.update_one(
            {'_id': safe_object_id(budget_id), 'user_id': user_id},
            {'$set': update_data}
        )

        if result.matched_count == 0:
            return jsonify({'message': 'Orçamento não encontrado'}), 404
    else:
        budget = next((b for b in memory_storage['budgets']
                      if b['_id'] == budget_id and b['user_id'] == user_id), None)

        if not budget:
            return jsonify({'message': 'Orçamento não encontrado'}), 404

        budget.update(update_data)

    return jsonify({'message': 'Orçamento atualizado com sucesso'})

@app.route('/api/budgets/<budget_id>', methods=['DELETE'])
@token_required
@with_connection_retry(max_retries=3)
def delete_budget(current_user, budget_id):
    user_id = str(current_user['_id'])

    if db_manager.db is not None:
        result = budgets_collection.delete_one({
            '_id': safe_object_id(budget_id),
            'user_id': user_id
        })

        if result.deleted_count == 0:
            return jsonify({'message': 'Orçamento não encontrado'}), 404
    else:
        budget = next((b for b in memory_storage['budgets']
                      if b['_id'] == budget_id and b['user_id'] == user_id), None)

        if not budget:
            return jsonify({'message': 'Orçamento não encontrado'}), 404

        memory_storage['budgets'].remove(budget)

    return jsonify({'message': 'Orçamento excluído com sucesso'})

# Accounts Routes
@app.route('/api/accounts', methods=['GET'])
@token_required
@with_connection_retry(max_retries=3)
def get_accounts(current_user):
    user_id = str(current_user['_id'])

    if db_manager.db is not None:
        accounts = list(accounts_collection.find({'user_id': user_id}))
    else:
        accounts = [a for a in memory_storage['accounts'] if a['user_id'] == user_id]

    return jsonify({'accounts': serialize_doc(accounts)})

@app.route('/api/accounts/recalculate', methods=['POST'])
@token_required
@with_connection_retry(max_retries=3)
def recalculate_all_balances_route(current_user):
    user_id = str(current_user['_id'])
    
    if db_manager.db is not None:
        accounts = list(accounts_collection.find({'user_id': user_id}))
    else:
        accounts = [a for a in memory_storage['accounts'] if a['user_id'] == user_id]
        
    for account in accounts:
        recalculate_account_balance(user_id, str(account['_id']))
        
    return jsonify({'message': 'Saldos de todas as contas recalculados com sucesso!'})

@app.route('/api/accounts', methods=['POST'])
@token_required
@with_connection_retry(max_retries=3)
def create_account(current_user):
    data = request.get_json()

    required_fields = ['name', 'type']
    if not data or not all(k in data for k in required_fields):
        return jsonify({'message': 'Dados incompletos'}), 400

    user_id = str(current_user['_id'])

    account_data = {
        'name': data['name'],
        'type': data['type'],
        'balance': round(float(data.get('balance', 0)), 2),
        'user_id': user_id,
        'created_at': datetime.now(timezone.utc)
    }

    if data['type'] == 'cartao':
        credit_limit = round(float(data.get('credit_limit', 0)), 2)
        closing_day = int(data.get('closing_day', 1))

        if closing_day < 1 or closing_day > 31:
            return jsonify({'message': 'Dia de fechamento deve ser entre 1 e 31'}), 400

        account_data['credit_limit'] = credit_limit
        account_data['closing_day'] = closing_day
        account_data['balance'] = credit_limit
        account_data['last_reset_date'] = None
    else:
        account_data['initial_balance'] = account_data['balance']

    if db_manager.db is not None:
        result = accounts_collection.insert_one(account_data)
        account_id = str(result.inserted_id)
    else:
        account_id = get_next_id()
        account_data['_id'] = account_id
        memory_storage['accounts'].append(account_data)

    return jsonify({'message': 'Conta criada com sucesso', 'id': account_id}), 201

@app.route('/api/accounts/<account_id>', methods=['PUT'])
@token_required
@with_connection_retry(max_retries=3)
def update_account(current_user, account_id):
    data = request.get_json()
    user_id = str(current_user['_id'])

    account = find_account(user_id, account_id)
    if not account:
        return jsonify({'message': 'Conta não encontrada'}), 404
    update_data = {}
    for field in ['name', 'type', 'balance', 'credit_limit', 'closing_day']:
        if field in data:
            if field in ['balance', 'credit_limit']:
                update_data[field] = round(float(data[field]), 2)
            elif field == 'closing_day':
                closing_day = int(data[field])
                if closing_day < 1 or closing_day > 31:
                    return jsonify({'message': 'Dia de fechamento deve ser entre 1 e 31'}), 400
                update_data[field] = closing_day
            else:
                update_data[field] = data[field]

    old_card = account['type'] == 'cartao'
    new_card = update_data.get('type', account['type']) == 'cartao'
    if new_card:
        # O cliente antigo envia o limite inteiro no campo balance até ao renomear.
        update_data.pop('balance', None)
        limit = update_data.get('credit_limit', account.get('credit_limit', 0))
        if limit < 0:
            raise ValueError('Limite inválido')
        if not old_card:
            update_data['balance'] = limit
        elif limit != account.get('credit_limit', 0):
            used = account.get('credit_limit', 0) - account.get('balance', 0)
            update_data['balance'] = round(limit - used, 2)
    elif old_card or 'balance' in update_data:
        current = update_data.get('balance', 0)
        update_data['balance'] = current
        update_data['initial_balance'] = round(current - account_activity(user_id, account_id), 2)

    update_data['updated_at'] = datetime.now(timezone.utc)

    if db_manager.db is not None:
        query = {'_id': account['_id'], 'user_id': user_id}
        if 'balance' in update_data:
            query['balance'] = account.get('balance')
        result = accounts_collection.update_one(
            query,
            {'$set': update_data}
        )

        if result.matched_count == 0:
            return jsonify({'message': 'Conta alterada. Atualize antes de salvar.'}), 409
    else:
        account = next((a for a in memory_storage['accounts']
                       if a['_id'] == account_id and a['user_id'] == user_id), None)

        if not account:
            return jsonify({'message': 'Conta não encontrada'}), 404

        account.update(update_data)

    return jsonify({'message': 'Conta atualizada com sucesso'})

@app.route('/api/accounts/<account_id>', methods=['DELETE'])
@token_required
@with_connection_retry(max_retries=3)
def delete_account(current_user, account_id):
    user_id = str(current_user['_id'])

    # Não deixar lançamentos órfãos nem permitir estornos parciais.
    for collection, field in [('transactions', 'account_id'), ('incomes', 'account_id'),
                              ('transfers', 'from_account_id'), ('transfers', 'to_account_id')]:
        if db_manager.db is not None:
            linked = db_manager.db[collection].find_one({'user_id': user_id, field: account_id}, {'_id': 1})
        else:
            linked = any(row['user_id'] == user_id and row.get(field) == account_id
                         for row in memory_storage[collection])
        if linked:
            return jsonify({'message': 'Conta com movimentações. Remova ou transfira os lançamentos e estorne as transferências vinculadas antes de excluir.'}), 409

    if db_manager.db is not None:
        result = accounts_collection.delete_one({
            '_id': safe_object_id(account_id),
            'user_id': user_id
        })

        if result.deleted_count == 0:
            return jsonify({'message': 'Conta não encontrada'}), 404
    else:
        account = next((a for a in memory_storage['accounts']
                       if a['_id'] == account_id and a['user_id'] == user_id), None)

        if not account:
            return jsonify({'message': 'Conta não encontrada'}), 404

        memory_storage['accounts'].remove(account)

    return jsonify({'message': 'Conta excluída com sucesso'})


# =====================================================
# ENDPOINT DE DEBUG PARA CARTÃO DE CRÉDITO
# =====================================================

@app.route('/api/debug/credit-card/<account_id>', methods=['GET'])
@token_required
@with_connection_retry(max_retries=3)
def debug_credit_card(current_user, account_id):
    """Endpoint de debug para diagnosticar problemas no cartão de crédito"""
    user_id = str(current_user['_id'])
    
    try:
        # Buscar o cartão
        if db_manager.db is not None:
            card = accounts_collection.find_one({
                '_id': safe_object_id(account_id),
                'user_id': user_id,
                'type': 'cartao'
            })
            
            if not card:
                return jsonify({'message': 'Cartão não encontrado'}), 404
            
            # Buscar todas as transações do cartão
            transactions = list(transactions_collection.find({
                'user_id': user_id,
                'account_id': account_id
            }))
            
            # Calcular o saldo correto
            total_expenses = 0
            total_income = 0
            
            for t in transactions:
                expense = t.get('expense', 0)
                income = t.get('income', 0)
                total_expenses += expense
                total_income += income
            
            credit_limit = card.get('credit_limit', 0)
            current_balance = card.get('balance', 0)
            correct_balance = credit_limit - total_expenses + total_income
            
            return jsonify({
                'debug_info': {
                    'card_name': card.get('name'),
                    'credit_limit': credit_limit,
                    'current_balance_in_db': current_balance,
                    'correct_balance': correct_balance,
                    'difference': current_balance - correct_balance,
                    'total_transactions': len(transactions),
                    'total_expenses': total_expenses,
                    'total_income': total_income,
                    'is_balance_correct': current_balance == correct_balance
                },
                'transactions': serialize_doc(transactions)
            })
        else:
            return jsonify({'message': 'Debug disponível apenas com MongoDB'}), 400
            
    except Exception as e:
        return jsonify({'message': f'Erro: {str(e)}'}), 500


@app.route('/api/debug/credit-card/<account_id>/fix', methods=['POST'])
@token_required
@with_connection_retry(max_retries=3)
def fix_credit_card_balance(current_user, account_id):
    """Endpoint para corrigir o saldo do cartão de crédito"""
    user_id = str(current_user['_id'])
    
    try:
        if db_manager.db is not None:
            card = accounts_collection.find_one({
                '_id': safe_object_id(account_id),
                'user_id': user_id,
                'type': 'cartao'
            })
            
            if not card:
                return jsonify({'message': 'Cartão não encontrado'}), 404
            if card.get('hybrid_limit_at'):
                return jsonify(message='Atualize o limite na central de revisão.'), 409
            
            # Buscar todas as transações do cartão
            transactions = list(transactions_collection.find({
                'user_id': user_id,
                'account_id': account_id
            }))
            
            # Calcular o saldo correto
            total_expenses = 0
            total_income = 0
            
            for t in transactions:
                expense = t.get('expense', 0)
                income = t.get('income', 0)
                total_expenses += expense
                total_income += income
            
            credit_limit = card.get('credit_limit', 0)
            old_balance = card.get('balance', 0)
            correct_balance = credit_limit - total_expenses + total_income
            
            # Atualizar o saldo
            accounts_collection.update_one(
                {'_id': safe_object_id(account_id)},
                {'$set': {
                    'balance': correct_balance,
                    'updated_at': datetime.now(timezone.utc)
                }}
            )
            
            return jsonify({
                'message': 'Saldo do cartão corrigido com sucesso!',
                'fix_result': {
                    'card_name': card.get('name'),
                    'credit_limit': credit_limit,
                    'old_balance': old_balance,
                    'new_balance': correct_balance,
                    'total_expenses': total_expenses,
                    'total_income': total_income,
                    'correction_amount': correct_balance - old_balance
                }
            })
        else:
            return jsonify({'message': 'Correção disponível apenas com MongoDB'}), 400
            
    except Exception as e:
        return jsonify({'message': f'Erro: {str(e)}'}), 500


# =====================================================
# ROTAS DE RESET DE CARTÃO DE CRÉDITO
# =====================================================

@app.route('/api/accounts/check-resets', methods=['POST'])
@token_required
@with_connection_retry(max_retries=3)
def check_credit_card_resets(current_user):
    user_id = str(current_user['_id'])

    reset_cards = check_and_reset_credit_cards(user_id)

    return jsonify({
        'message': f'{len(reset_cards)} cartão(ões) resetado(s)' if reset_cards else 'Nenhum cartão para resetar hoje',
        'reset_cards': reset_cards,
        'reset_count': len(reset_cards)
    })

@app.route('/api/accounts/<account_id>/reset', methods=['POST'])
@token_required
@with_connection_retry(max_retries=3)
def manual_reset_credit_card(current_user, account_id):
    user_id = str(current_user['_id'])
    if (find_account(user_id, account_id) or {}).get('hybrid_limit_at'):
        return jsonify(message='Atualize o limite na central de revisão.'), 409

    result = force_reset_credit_card(user_id, account_id)

    if result:
        return jsonify({
            'message': f'Cartão "{result["name"]}" resetado com sucesso!',
            'card': result
        })
    else:
        return jsonify({'message': 'Cartão não encontrado ou não é um cartão de crédito'}), 404

@app.route('/api/accounts/credit-cards', methods=['GET'])
@token_required
@with_connection_retry(max_retries=3)
def get_credit_cards(current_user):
    user_id = str(current_user['_id'])

    if db_manager.db is not None:
        credit_cards = list(accounts_collection.find({
            'user_id': user_id,
            'type': 'cartao'
        }))
    else:
        credit_cards = [a for a in memory_storage['accounts']
                       if a['user_id'] == user_id and a['type'] == 'cartao']

    today = datetime.now(BUSINESS_TZ).date()
    cards_with_info = []

    for card in credit_cards:
        card_info = serialize_doc(card)
        closing_day = card.get('closing_day', 1)

        closing = today.replace(day=min(closing_day, calendar.monthrange(today.year, today.month)[1]))
        if closing < today:
            following = closing.replace(day=28) + timedelta(days=4)
            closing = following.replace(day=min(closing_day, calendar.monthrange(following.year, following.month)[1]))
        card_info['days_until_closing'] = (closing - today).days
        card_info['is_closing_today'] = closing == today
        card_info['used_limit'] = card.get('credit_limit', 0) - card.get('balance', 0)
        card_info['usage_percentage'] = (
            (card_info['used_limit'] / card.get('credit_limit', 1)) * 100
            if card.get('credit_limit', 0) > 0 else 0
        )

        cards_with_info.append(card_info)

    return jsonify({'credit_cards': cards_with_info})

@app.route('/api/accounts/reset-history', methods=['GET'])
@token_required
@with_connection_retry(max_retries=3)
def get_reset_history(current_user):
    user_id = str(current_user['_id'])

    if db_manager.db is not None:
        history = list(credit_card_resets_collection.find({
            'user_id': user_id
        }).sort('reset_date', -1).limit(50))
    else:
        history = [r for r in memory_storage['credit_card_resets'] if r['user_id'] == user_id]
        history.sort(key=lambda x: x.get('reset_date', datetime.min), reverse=True)
        history = history[:50]

    return jsonify({'history': serialize_doc(history)})


# Goals Routes
def user_rows(user_id, collection, **filters):
    query = {'user_id': user_id, **filters}
    if db_manager.db is not None:
        return db_manager.db[collection].find(query)
    return (r for r in memory_storage[collection] if all(r.get(k) == v for k, v in query.items()))


def transfer_projection(user_id, expenses=None, incomes=None, transfers=(), **filters):
    if expenses is None:
        expenses = list(user_rows(user_id, 'transactions', **filters))
    if incomes is None:
        incomes = list(user_rows(user_id, 'incomes', **filters))
    return bank_sync.transfer_view(user_id, expenses, incomes, user_rows(user_id,'accounts'), transfers)


def goal_progress(user_id, goals):
    """Calcula o mês corrente sem sobrescrever metas manuais ou encerradas."""
    active = [g for g in goals if g.get('automatic') and g.get('status') == 'ativa']
    if not active:
        return
    month = datetime.now(BUSINESS_TZ).strftime('%Y-%m')
    rows, receipts, _, _ = transfer_projection(user_id)
    income = sum(r['amount'] for r in receipts if r.get('month') == month)
    expenses = 0
    by_category = {}
    visible, _ = bank_sync.expense_view(rows,
                                        user_rows(user_id,'accounts'), user_rows(user_id,'categories'))
    for row in visible:
        if row.get('month') != month:
            continue
        income += row.get('income', 0)
        expense = row.get('expense', 0)
        expenses += expense
        key = row.get('category_id')
        by_category[key] = by_category.get(key, 0) + expense
    for goal in active:
        if goal['goal_type'] == 'income':
            value = income
        elif goal['goal_type'] == 'expense_limit':
            key = goal.get('category_id')
            value = by_category.get(key, 0) if key else expenses
        else:
            value = income - expenses
        goal['current_amount'] = round(value, 2)


def validate_goal(data):
    if data.get('goal_type', 'savings') not in ('savings', 'income', 'expense_limit'):
        raise ValueError('Tipo de meta inválido')
    if data.get('status', 'ativa') not in ('ativa', 'concluida', 'pausada'):
        raise ValueError('Status de meta inválido')
    if 'target_amount' in data and float(data['target_amount']) <= 0:
        raise ValueError('O valor alvo precisa ser positivo')
    if 'deadline' in data:
        datetime.strptime(data['deadline'], '%Y-%m-%d')
    if not isinstance(data.get('automatic', False), bool):
        raise ValueError('Modo de progresso inválido')


@app.route('/api/goals', methods=['GET'])
@token_required
@with_connection_retry(max_retries=3)
def get_goals(current_user):
    user_id = str(current_user['_id'])
    goals = [dict(g) for g in user_rows(user_id, 'goals')]
    goal_progress(user_id, goals)
    return jsonify({'goals': serialize_doc(goals)})

@app.route('/api/goals', methods=['POST'])
@token_required
@with_connection_retry(max_retries=3)
def create_goal(current_user):
    data = request.get_json()

    required_fields = ['name', 'target_amount', 'deadline']
    if not data or not all(k in data for k in required_fields):
        return jsonify({'message': 'Dados incompletos'}), 400

    user_id = str(current_user['_id'])

    validate_goal(data)
    goal_data = {
        'description': data.get('description', ''),
        'goal_type': data.get('goal_type', 'savings'),
        'category_id': data.get('category_id'),
        'automatic': data.get('automatic', False),
        'name': data['name'],
        'target_amount': float(data['target_amount']),
        'current_amount': float(data.get('current_amount', 0)),
        'deadline': data['deadline'],
        'status': 'ativa',
        'user_id': user_id,
        'created_at': datetime.now(timezone.utc)
    }

    if db_manager.db is not None:
        result = goals_collection.insert_one(goal_data)
        goal_id = str(result.inserted_id)
    else:
        goal_id = get_next_id()
        goal_data['_id'] = goal_id
        memory_storage['goals'].append(goal_data)

    return jsonify({'message': 'Meta criada com sucesso', 'id': goal_id}), 201

@app.route('/api/goals/<goal_id>', methods=['PUT'])
@token_required
@with_connection_retry(max_retries=3)
def update_goal(current_user, goal_id):
    data = request.get_json()
    user_id = str(current_user['_id'])

    update_data = {}
    validate_goal(data)
    if data.get('status') in ('concluida', 'pausada'):
        key = safe_object_id(goal_id) if db_manager.db is not None else goal_id
        previous = next(user_rows(user_id, 'goals', _id=key), None)
        if previous and previous.get('automatic'):
            snapshot = dict(previous)
            goal_progress(user_id, [snapshot])
            update_data['current_amount'] = snapshot['current_amount']
    for field in ['name', 'target_amount', 'current_amount', 'deadline', 'status',
                  'description', 'goal_type', 'category_id', 'automatic']:
        if field in data:
            if field in ['target_amount', 'current_amount']:
                update_data[field] = float(data[field])
            else:
                update_data[field] = data[field]

    update_data['updated_at'] = datetime.now(timezone.utc)

    if db_manager.db is not None:
        result = goals_collection.update_one(
            {'_id': safe_object_id(goal_id), 'user_id': user_id},
            {'$set': update_data}
        )

        if result.matched_count == 0:
            return jsonify({'message': 'Meta não encontrada'}), 404
    else:
        goal = next((g for g in memory_storage['goals']
                    if g['_id'] == goal_id and g['user_id'] == user_id), None)

        if not goal:
            return jsonify({'message': 'Meta não encontrada'}), 404

        goal.update(update_data)

    return jsonify({'message': 'Meta atualizada com sucesso'})

@app.route('/api/goals/<goal_id>', methods=['DELETE'])
@token_required
@with_connection_retry(max_retries=3)
def delete_goal(current_user, goal_id):
    user_id = str(current_user['_id'])

    if db_manager.db is not None:
        result = goals_collection.delete_one({
            '_id': safe_object_id(goal_id),
            'user_id': user_id
        })

        if result.deleted_count == 0:
            return jsonify({'message': 'Meta não encontrada'}), 404
    else:
        goal = next((g for g in memory_storage['goals']
                    if g['_id'] == goal_id and g['user_id'] == user_id), None)

        if not goal:
            return jsonify({'message': 'Meta não encontrada'}), 404

        memory_storage['goals'].remove(goal)

    return jsonify({'message': 'Meta excluída com sucesso'})

# Statistics Route
@app.route('/api/stats')
@token_required
@with_connection_retry(max_retries=3)
def get_stats(current_user):
    user_id = str(current_user['_id'])

    if db_manager.db is not None:
        total_transactions = transactions_collection.count_documents({'user_id': user_id})
        total_categories = categories_collection.count_documents({'user_id': user_id})
        total_accounts = accounts_collection.count_documents({'user_id': user_id})
    else:
        total_transactions = len([t for t in memory_storage['transactions'] if t['user_id'] == user_id])
        total_categories = len([c for c in memory_storage['categories'] if c['user_id'] == user_id])
        total_accounts = len([a for a in memory_storage['accounts'] if a['user_id'] == user_id])

    return jsonify({
        'status': 'online',
        'database': 'MongoDB Atlas' if db_manager.db is not None else 'Memory Storage',
        'total_transactions': total_transactions,
        'total_categories': total_categories,
        'total_accounts': total_accounts,
        'version': '2.3.0'
    })

# =====================================================
# TRANSFERÊNCIA ENTRE CONTAS
# =====================================================

transfers_collection = db.transfers if db is not None else None

memory_storage['transfers'] = []

@app.route('/api/transfers', methods=['GET'])
@token_required
@with_connection_retry(max_retries=3)
def get_transfers(current_user):
    user_id = str(current_user['_id'])

    if db_manager.db is not None:
        transfers = list(db_manager.db.transfers.find({'user_id': user_id}).sort('created_at', -1))
    else:
        transfers = [t for t in memory_storage['transfers'] if t['user_id'] == user_id]
        transfers.sort(key=lambda x: x.get('created_at', datetime.min), reverse=True)

    _, _, transfers, _ = transfer_projection(user_id, transfers=transfers)
    return jsonify({'transfers': serialize_doc(transfers)})


@app.route('/api/transfers', methods=['POST'])
@token_required
@with_connection_retry(max_retries=3)
def create_transfer(current_user):
    data = request.get_json()
    user_id = str(current_user['_id'])

    required_fields = ['from_account_id', 'to_account_id', 'amount']
    if not data or not all(k in data for k in required_fields):
        return jsonify({'message': 'Dados incompletos. Informe conta de origem, destino e valor.'}), 400

    from_id = data['from_account_id']
    to_id = data['to_account_id']
    amount = float(data['amount'])
    description = data.get('description', 'Transferência entre contas')
    date = data.get('date', datetime.now(BUSINESS_TZ).strftime('%Y-%m'))

    if from_id == to_id:
        return jsonify({'message': 'Conta de origem e destino não podem ser iguais.'}), 400

    if amount <= 0:
        return jsonify({'message': 'O valor da transferência deve ser maior que zero.'}), 400

    # Buscar contas
    if db_manager.db is not None:
        from_account = accounts_collection.find_one({'_id': safe_object_id(from_id), 'user_id': user_id})
        to_account = accounts_collection.find_one({'_id': safe_object_id(to_id), 'user_id': user_id})
    else:
        from_account = next((a for a in memory_storage['accounts'] if a['_id'] == from_id and a['user_id'] == user_id), None)
        to_account = next((a for a in memory_storage['accounts'] if a['_id'] == to_id and a['user_id'] == user_id), None)

    if not from_account:
        return jsonify({'message': 'Conta de origem não encontrada.'}), 404
    if not to_account:
        return jsonify({'message': 'Conta de destino não encontrada.'}), 404

    # Verificar saldo suficiente (exceto cartão de crédito como destino)
    if from_account.get('type') != 'cartao':
        available_balance = round(float(from_account.get('balance', 0) or 0), 2)
        transfer_amount = round(amount, 2)
        if available_balance < transfer_amount:
            return jsonify({'message': f'Saldo insuficiente na conta "{from_account.get("name")}". Saldo disponível: R$ {available_balance:.2f}'}), 400

    # Registrar a transferência
    transfer_data = {
        'from_account_id_cycle': from_account.get('cycle_id'),
        'to_account_id_cycle': to_account.get('cycle_id'),
        'user_id': user_id,
        'from_account_id': from_id,
        'from_account_name': from_account.get('name'),
        'to_account_id': to_id,
        'to_account_name': to_account.get('name'),
        'amount': amount,
        'description': description,
        'date': date,
        'created_at': datetime.now(timezone.utc)
    }

    if db_manager.db is not None:
        # Tenta rodar insert + débito + crédito como transação atômica do
        # MongoDB (se o cluster suportar — Atlas M0 suporta, por rodar como
        # replica set). Se não suportar (ex: mongod standalone local), cai
        # de volta pro caminho sequencial de antes, que já existia.
        transfer_id = None
        try:
            with db_manager.client.start_session() as session:
                with session.start_transaction():
                    result = db_manager.db.transfers.insert_one(transfer_data, session=session)
                    transfer_id = str(result.inserted_id)

                    amount_rounded = round(float(amount), 2)
                    accounts_collection.update_one(
                        {'_id': safe_object_id(from_id), 'user_id': user_id},
                        {'$inc': {'balance': -amount_rounded},
                         '$set': {'updated_at': datetime.now(timezone.utc)}},
                        session=session
                    )
                    accounts_collection.update_one(
                        {'_id': safe_object_id(to_id), 'user_id': user_id},
                        {'$inc': {'balance': amount_rounded},
                         '$set': {'updated_at': datetime.now(timezone.utc)}},
                        session=session
                    )
        except (NotImplementedError, pymongo.errors.ConfigurationError, pymongo.errors.OperationFailure) as e:
            if isinstance(e, pymongo.errors.OperationFailure) and e.code != 20:
                raise
            print(f"⚠️ Transação atômica indisponível, usando caminho sequencial: {e}")
            result = db_manager.db.transfers.insert_one(transfer_data)
            transfer_id = str(result.inserted_id)
            update_account_balance(user_id, from_id, -amount)
            update_account_balance(user_id, to_id, amount)
    else:
        transfer_id = get_next_id()
        transfer_data['_id'] = transfer_id
        memory_storage['transfers'].append(transfer_data)
        # Sem banco real (modo memória, um processo só) não há concorrência
        # de verdade, então o caminho sequencial já é seguro aqui.
        update_account_balance(user_id, from_id, -amount)
        update_account_balance(user_id, to_id, amount)

    print(f"💸 Transferência: R$ {amount:.2f} de '{from_account.get('name')}' para '{to_account.get('name')}'")

    # Buscar saldos atualizados para retornar ao frontend
    try:
        if db_manager.db is not None:
            updated_from = accounts_collection.find_one({'_id': safe_object_id(from_id), 'user_id': user_id})
            updated_to = accounts_collection.find_one({'_id': safe_object_id(to_id), 'user_id': user_id})
            new_from_balance = updated_from.get('balance', 0) if updated_from else None
            new_to_balance = updated_to.get('balance', 0) if updated_to else None
        else:
            updated_from = next((a for a in memory_storage['accounts'] if a['_id'] == from_id), None)
            updated_to = next((a for a in memory_storage['accounts'] if a['_id'] == to_id), None)
            new_from_balance = updated_from.get('balance', 0) if updated_from else None
            new_to_balance = updated_to.get('balance', 0) if updated_to else None
    except Exception:
        new_from_balance = None
        new_to_balance = None

    return jsonify({
        'message': f'Transferência de R$ {amount:.2f} realizada com sucesso!',
        'transfer_id': transfer_id,
        'from_account': from_account.get('name'),
        'from_account_id': from_id,
        'to_account': to_account.get('name'),
        'to_account_id': to_id,
        'amount': amount,
        'new_from_balance': new_from_balance,
        'new_to_balance': new_to_balance
    }), 201


@app.route('/api/transfers/<transfer_id>', methods=['DELETE'])
@token_required
@with_connection_retry(max_retries=3)
def delete_transfer(current_user, transfer_id):
    user_id = str(current_user['_id'])

    if db_manager.db is not None:
        transfer = db_manager.db.transfers.find_one({'_id': safe_object_id(transfer_id), 'user_id': user_id})
        if not transfer:
            return jsonify({'message': 'Transferência não encontrada.'}), 404

        if not all(find_account(user_id, transfer[key]) for key in ('from_account_id', 'to_account_id')):
            return jsonify({'message': 'Estorno bloqueado: uma das contas não existe mais.'}), 409
        if affects_balance(user_id, transfer, 'from_account_id'):
            update_account_balance(user_id, transfer['from_account_id'], transfer['amount'])
        if affects_balance(user_id, transfer, 'to_account_id'):
            update_account_balance(user_id, transfer['to_account_id'], -transfer['amount'])

        db_manager.db.transfers.delete_one({'_id': safe_object_id(transfer_id), 'user_id': user_id})
    else:
        transfer = next((t for t in memory_storage['transfers'] if t['_id'] == transfer_id and t['user_id'] == user_id), None)
        if not transfer:
            return jsonify({'message': 'Transferência não encontrada.'}), 404

        if not all(find_account(user_id, transfer[key]) for key in ('from_account_id', 'to_account_id')):
            return jsonify({'message': 'Estorno bloqueado: uma das contas não existe mais.'}), 409
        if affects_balance(user_id, transfer, 'from_account_id'):
            update_account_balance(user_id, transfer['from_account_id'], transfer['amount'])
        if affects_balance(user_id, transfer, 'to_account_id'):
            update_account_balance(user_id, transfer['to_account_id'], -transfer['amount'])
        memory_storage['transfers'].remove(transfer)

    return jsonify({'message': 'Transferência estornada e excluída com sucesso!'})

# NOTE: update_account_balance está definida uma única vez, em cima (perto de
# recalculate_account_balance), com o arredondamento de float aplicado antes
# do $inc. A duplicata sem rounding que existia aqui foi removida (era ela
# quem realmente rodava, por ser a última definição do módulo).

# Export Routes
@app.route('/api/export/<format>', methods=['GET'])
@token_required
@with_connection_retry(max_retries=3)
def export_data(current_user, format):
    user_id = str(current_user['_id'])

    if db_manager.db is not None:
        transactions = list(transactions_collection.find({'user_id': user_id}))
        categories = list(categories_collection.find({'user_id': user_id}))
    else:
        transactions = [t for t in memory_storage['transactions'] if t['user_id'] == user_id]
        categories = [c for c in memory_storage['categories'] if c['user_id'] == user_id]

    transactions, receipts, _, _ = transfer_projection(user_id, expenses=transactions)
    transactions, _ = bank_sync.expense_view(transactions, user_rows(user_id,'accounts'), categories)
    category_lookup = {str(c['_id']): c['name'] for c in categories}

    export_data = []
    for t in transactions:
        export_data.append({
            'Data': t.get('date', '') or '',
            'Mês': t.get('month', ''),
            'Motivo': t.get('reason', ''),
            'Valor Gasto (R$)': t.get('expense', 0),
            'Valor Atual (R$)': t.get('current_value', 0),
            'Categoria': category_lookup.get(str(t.get('category_id')), 'Transferência' if
                (t.get('reason') or '').startswith('Transferência:') else 'Sem categoria'),
            'Valor Recebido (R$)': t.get('income', 0)
        })

    for item in receipts:
        export_data.append({
            'Data': item.get('date') or '',
            'Mês': item.get('month', ''),
            'Motivo': item.get('source', ''),
            'Valor Gasto (R$)': 0,
            'Valor Atual (R$)': 0,
            'Categoria': '',
            'Valor Recebido (R$)': item.get('amount', 0),
            'Tipo': 'Receita'
        })
    for row in export_data:
        row.setdefault('Tipo', 'Transação')
        for field in ('Motivo', 'Categoria', 'Data', 'Mês'):
            if str(row[field]).startswith(('=', '+', '-', '@')):
                row[field] = "'" + str(row[field])
    df = pd.DataFrame(export_data, columns=['Data', 'Mês', 'Motivo', 'Valor Gasto (R$)',
                                           'Valor Atual (R$)', 'Categoria', 'Valor Recebido (R$)', 'Tipo'])
    if format == 'csv':
        output = io.StringIO()
        df.to_csv(output, index=False, encoding='utf-8')
        output.seek(0)

        return send_file(
            io.BytesIO(output.getvalue().encode('utf-8')),
            mimetype='text/csv',
            as_attachment=True,
            download_name=f'financeiro_{datetime.now().strftime("%Y%m%d")}.csv'
        )

    elif format == 'excel':
        output = io.BytesIO()
        with pd.ExcelWriter(output, engine='openpyxl') as writer:
            df.to_excel(writer, sheet_name='Transações', index=False)
        output.seek(0)

        return send_file(
            output,
            mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            as_attachment=True,
            download_name=f'financeiro_{datetime.now().strftime("%Y%m%d")}.xlsx'
        )

    else:
        return jsonify({'message': 'Formato não suportado'}), 400

# Import Route
@app.route('/api/import', methods=['POST'])
@token_required
@with_connection_retry(max_retries=3)
def import_data(current_user):
    if 'file' not in request.files:
        return jsonify({'message': 'Nenhum arquivo enviado'}), 400

    file = request.files['file']
    if file.filename == '':
        return jsonify({'message': 'Nenhum arquivo selecionado'}), 400

    # Sanitiza o nome e valida a extensão
    safe_name = secure_filename(file.filename)
    _, ext = os.path.splitext(safe_name)
    ext = ext.lower()
    if ext not in ('.csv', '.xlsx'):
        return jsonify({'message': 'Formato não suportado. Use .csv ou .xlsx'}), 400

    user_id = str(current_user['_id'])

    # Conta de destino é obrigatória — sem ela, as transações importadas
    # ficavam "soltas" (sem account_id) e nunca entravam no saldo de nenhuma
    # conta, mesmo aparecendo na lista de transações.
    account_id = request.form.get('account_id', '').strip()
    if not account_id:
        return jsonify({'message': 'Informe a conta de destino da importação.'}), 400

    if db_manager.db is not None:
        target_account = accounts_collection.find_one({'_id': safe_object_id(account_id), 'user_id': user_id})
    else:
        target_account = next((a for a in memory_storage['accounts']
                               if a['_id'] == account_id and a['user_id'] == user_id), None)
    if not target_account:
        return jsonify({'message': 'Conta de destino não encontrada.'}), 404

    try:
        if ext == '.csv':
            df = pd.read_csv(file)
        else:
            df = pd.read_excel(file)
        df = df.fillna('')

        if db_manager.db is not None:
            categories = list(categories_collection.find({'user_id': user_id}))
        else:
            categories = [c for c in memory_storage['categories'] if c['user_id'] == user_id]

        category_lookup = {c['name']: str(c['_id']) for c in categories}

        # ── Fase 1: Descobrir categorias novas e criá-las em lote ─────────────
        new_category_names = set()
        for _, row in df.iterrows():
            name = str(row.get('Categoria', '') or '').strip()
            if name and name not in category_lookup:
                new_category_names.add(name)

        if new_category_names:
            now = datetime.now(timezone.utc)
            new_cats = [
                {'name': n, 'user_id': user_id, 'created_at': now}
                for n in new_category_names
            ]
            if db_manager.db is not None:
                result = categories_collection.insert_many(new_cats)
                for cat, inserted_id in zip(new_cats, result.inserted_ids):
                    category_lookup[cat['name']] = str(inserted_id)
            else:
                for cat in new_cats:
                    cat['_id'] = get_next_id()
                    memory_storage['categories'].append(cat)
                    category_lookup[cat['name']] = cat['_id']

        # ── Fase 1.5: Carregar idempotency_keys já importadas para esta conta,
        # pra reimportar o mesmo arquivo (ou o mesmo período) não duplicar. ──
        if db_manager.db is not None:
            existing_keys = set(
                t.get('idempotency_key') for t in transactions_collection.find(
                    {'user_id': user_id, 'account_id': account_id, 'idempotency_key': {'$exists': True}},
                    {'idempotency_key': 1}
                )
            )
        else:
            existing_keys = {
                t.get('idempotency_key') for t in memory_storage['transactions']
                if t['user_id'] == user_id and t.get('account_id') == account_id and t.get('idempotency_key')
            }

        # ── Fase 2: Construir todos os documentos em memória ──────────────────
        existing_keys.update(r['idempotency_key'] for r in user_rows(user_id, 'incomes', account_id=account_id)
                             if r.get('idempotency_key'))
        incomes_to_insert = []
        transactions_to_insert = []
        imported_count = 0
        duplicates = 0
        errors = 0
        net_balance_change = 0.0
        occurrences = {}

        for _, row in df.iterrows():
            try:
                category_name = str(row.get('Categoria', '') or '').strip()
                category_id = category_lookup.get(category_name, '')
                month = str(row.get('Mês', '') or '')
                date_value = str(row.get('Data', '') or '')
                reason = str(row.get('Motivo', '') or '')
                expense = round(float(row.get('Valor Gasto (R$)', 0) or 0), 2)
                current_value = round(float(row.get('Valor Atual (R$)', 0) or 0), 2)
                income = round(float(row.get('Valor Recebido (R$)', 0) or 0), 2)

                is_income = row.get('Tipo') == 'Receita'
                idempotency_key = hashlib.sha256(
                    f"{user_id}|{account_id}|{month}|{reason}|{expense}|{income}".encode('utf-8')
                ).hexdigest()

                if is_income:
                    idempotency_key = 'income-' + idempotency_key
                # Lançamentos iguais podem ocorrer mais de uma vez no mesmo arquivo.
                ordinal = occurrences.get(idempotency_key, 0)
                occurrences[idempotency_key] = ordinal + 1
                if ordinal:
                    idempotency_key += f'-{ordinal}'
                if idempotency_key in existing_keys:
                    duplicates += 1
                    continue
                existing_keys.add(idempotency_key)  # evita duplicar dentro do próprio arquivo também

                if is_income:
                    incomes_to_insert.append({
                        'month': month, 'date': date_value, 'source': reason, 'amount': income,
                        'account_id': account_id, 'account_id_cycle': target_account.get('cycle_id'),
                        'user_id': user_id, 'idempotency_key': idempotency_key,
                        'created_at': datetime.now(timezone.utc)
                    })
                    imported_count += 1
                    net_balance_change += income
                    continue
                transactions_to_insert.append({
                    'account_id_cycle': target_account.get('cycle_id'),
                    'month':            month,
                    'date':             date_value,
                    'reason':           reason,
                    'expense':          expense,
                    'current_value':    current_value,
                    'category_id':      category_id,
                    'income':           income,
                    'account_id':       account_id,
                    'user_id':          user_id,
                    'idempotency_key':  idempotency_key,
                    'created_at':       datetime.now(timezone.utc)
                })
                net_balance_change += (income - expense)
                imported_count += 1
            except Exception as e:
                print(f"Erro ao processar linha: {e}")
                errors += 1
                continue

        # ── Fase 3: Inserção em lote (1 query em vez de N) ───────────────────
        if transactions_to_insert:
            if db_manager.db is not None:
                transactions_collection.insert_many(transactions_to_insert)
            else:
                for t in transactions_to_insert:
                    t['_id'] = get_next_id()
                    memory_storage['transactions'].append(t)

        if incomes_to_insert:
            if db_manager.db is not None:
                incomes_collection.insert_many(incomes_to_insert)
            else:
                for income_row in incomes_to_insert:
                    income_row['_id'] = get_next_id()
                    memory_storage['incomes'].append(income_row)

        if transactions_to_insert or incomes_to_insert:
            # Atualiza o saldo da conta de destino com o efeito líquido do
            # que foi importado (receitas - despesas), arredondado.
            update_account_balance(user_id, account_id, round(net_balance_change, 2))

        return jsonify({
            'message':    'Importação concluída',
            'imported':   imported_count,
            'duplicates': duplicates,
            'errors':     errors
        })

    except Exception as e:
        return jsonify({'message': f'Erro ao processar arquivo: {str(e)}'}), 400

# Static files serving
@app.route('/<path:filename>')
def serve_static(filename):
    """
    Serve arquivos estáticos de forma segura.
    Usa app.root_path (definido pelo Flask) em vez de __file__ para evitar
    problemas com gunicorn/uWSGI onde __file__ pode resolver inesperadamente.
    Apenas extensões da whitelist são servidas.
    """
    ALLOWED_EXTENSIONS = {'.html', '.css', '.js', '.ico', '.png', '.jpg', '.svg', '.webp', '.json'}

    _, ext = os.path.splitext(filename)
    if ext.lower() not in ALLOWED_EXTENSIONS:
        return "Not found", 404

    # app.root_path é sempre o diretório que contém app.py,
    # independente de como o processo foi iniciado
    try:
        response = send_from_directory(app.root_path, filename)
        # JS/CSS mudam com frequência durante o desenvolvimento; sem isso, o
        # navegador pode continuar usando uma versão em cache por horas mesmo
        # depois de um novo deploy, dando a impressão de que a correção "não
        # funcionou".
        if ext.lower() in {'.js', '.css'}:
            response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
            response.headers['Pragma'] = 'no-cache'
            response.headers['Expires'] = '0'
        return response
    except Exception:
        return "Not found", 404

# Health check endpoint
@app.route('/health')
def health_check():
    try:
        if db_manager.db is not None:
            db_manager.client.admin.command('ping')
            db_status = 'connected'
        else:
            db_status = 'memory'
    except Exception:
        db_status = 'disconnected'

    return jsonify({
        'status': 'unhealthy' if db_status == 'disconnected' else 'healthy',
        'database': db_status,
        'message': 'Banco indisponível' if db_status == 'disconnected' else 'Servidor ativo',
        'timestamp': datetime.now(timezone.utc).isoformat()
    }), 503 if db_status == 'disconnected' else 200


# =====================================================
# TRATAMENTO GLOBAL DE ERROS
# =====================================================

@app.errorhandler(ValueError)
def handle_invalid_id(e):
    """Captura IDs malformados (safe_object_id) e retorna 400 em vez de 500."""
    return jsonify({'message': str(e)}), 400

@app.errorhandler(404)
def handle_404(e):
    return jsonify({'message': 'Recurso não encontrado'}), 404

@app.errorhandler(413)
def handle_413(e):
    return jsonify({'message': 'Arquivo muito grande. Limite: 10 MB'}), 413

@app.errorhandler(429)
def handle_429(e):
    return jsonify({'message': 'Muitas tentativas. Aguarde um momento e tente novamente.'}), 429

# =====================================================
# ÍNDICES MONGODB — criados uma vez na inicialização
# =====================================================

def create_indexes():
    """Cria índices essenciais para performance."""
    if db_manager.db is None:
        return
    try:
        db = db_manager.db
        # Consultas frequentes por user_id em todas as coleções
        for col_name in ['transactions', 'incomes', 'budgets', 'accounts', 'goals',
                         'categories', 'transfers', 'credit_card_resets']:
            db[col_name].create_index('user_id')

        # Login — busca por email
        db.users.create_index('email', unique=True)

        # Transações — listagem e exportação ordenada por mês
        db.transactions.create_index([('user_id', 1), ('month', -1)])
        db.incomes.create_index([('user_id', 1), ('month', -1)])

        # Reset de cartão — busca por data
        db.credit_card_resets.create_index([('user_id', 1), ('reset_date', -1)])
        db.card_reviews.create_index([('user_id', 1), ('match', 1)], unique=True,
                                     partialFilterExpression={'decision': 'duplicate'})

        print('✅ Índices MongoDB criados/verificados com sucesso')
    except Exception as e:
        print(f'⚠️ Erro ao criar índices: {e}')

# Cria índices ao iniciar (não bloqueia se já existirem)
with app.app_context():
    create_indexes()

# =====================================================
# SCHEDULER — reset automático de cartão de crédito
# =====================================================
# Antes, o reset só acontecia quando o usuário abria o dashboard e o
# frontend chamava /api/credit-cards/check-resets. Agora roda 1x/dia
# sozinho, independente de qualquer usuário estar logado.
# check_and_reset_credit_cards() já é idempotente (guarda last_reset_date),
# então é seguro esse job rodar em mais de um worker do gunicorn ao mesmo
# tempo — o segundo worker só vai ver que já foi resetado hoje e pular.

def _reset_all_credit_cards_job():
    try:
        if db_manager.db is not None:
            user_ids = [str(u['_id']) for u in users_collection.find({}, {'_id': 1})]
        else:
            user_ids = [u['_id'] for u in memory_storage['users']]

        for uid in user_ids:
            try:
                check_and_reset_credit_cards(uid)
            except Exception as e:
                print(f"⚠️ Erro ao resetar cartões do usuário {uid}: {e}")
    except Exception as e:
        print(f"⚠️ Erro no job de reset de cartões: {e}")

_scheduler = BackgroundScheduler(timezone="America/Sao_Paulo")
_scheduler.add_job(
    _reset_all_credit_cards_job,
    'cron',
    hour=0,
    minute=5,
    id='reset_credit_cards_daily',
    replace_existing=True
)
bank_sync.install(sys.modules[__name__])
import card_review
card_review.install(sys.modules[__name__])
import hybrid
hybrid.install(sys.modules[__name__])
if os.getenv('RENDER'):
    import reconcile_once
    _scheduler.add_job(reconcile_once.execute, 'date', args=[sys.modules[__name__]], id='ledger90')
_scheduler.start()
print("✅ Scheduler de reset de cartões iniciado (roda todo dia às 00:05)")


if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port, debug=False)
