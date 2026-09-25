import 'package:drift/drift.dart';
import 'package:drift/native.dart';
import 'package:sqlite3_flutter_libs/sqlite3_flutter_libs.dart';

class AttendanceQueue extends Table {
  IntColumn get id => integer().autoIncrement()();
  TextColumn get employeeId => text()();
  TextColumn get companyId => text()();
  DateTimeColumn get checkIn => dateTime().nullable()();
  DateTimeColumn get checkOut => dateTime().nullable()();
  RealColumn get lat => real().nullable()();
  RealColumn get lng => real().nullable()();
  TextColumn get photoPath => text().nullable()();
  BoolColumn get synced => boolean().withDefault(const Constant(false))();
  DateTimeColumn get createdAt => dateTime().withDefault(currentDateAndTime)();
}

@DriftDatabase(tables: [AttendanceQueue])
class LocalDb extends _$LocalDb {
  LocalDb() : super(_open());
  @override
  int get schemaVersion => 1;
  Future<List<AttendanceQueueData>> pending() =>
      (select(attendanceQueue)..where((t) => t.synced.equals(false))).get();
  Future<int> markSynced(int id) =>
      (update(attendanceQueue)..where((t) => t.id.equals(id))).write(const AttendanceQueueCompanion(synced: Value(true)));
}

LazyDatabase _open() {
  return LazyDatabase(() async {
    await applyWorkaroundToOpenSqlite3OnOldAndroidVersions();
    return NativeDatabase.memory(); // swap to file for persistence
  });
}
