"""Import all models so SQLAlchemy metadata (and Alembic autogenerate) sees every table."""
from .activity import ActivityLog, CheckinSlot, DailyGoal  # noqa: F401
from .chat import ChatMessage, ChatSession, PendingAction  # noqa: F401
from .english import (EnglishConversation, EnglishConversationMessage, EnglishGrammarCategory,  # noqa: F401
                      EnglishGrammarLesson, EnglishLearnerProfile, EnglishQuestionAttempt, EnglishQuizAttempt,
                      EnglishQuizQuestion, EnglishSavedWord, EnglishUserProgress, EnglishVocabulary)
from .memory import PersonalMemory  # noqa: F401
from .notification import Notification  # noqa: F401
from .productivity import DailySummary, ProductivityScore  # noqa: F401
from .schedule import ScheduleChange, ScheduleItem, SchedulePlan, UploadedDocument  # noqa: F401
from .user import User, UserProfile  # noqa: F401
