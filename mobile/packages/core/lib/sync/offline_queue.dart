import '../storage/local_db.dart';
import '../api/api_client.dart';

class OfflineQueue {
  final LocalDb db;
  final ApiClient api;
  OfflineQueue({required this.db, required this.api});

  Future<void> enqueueCheckIn({required String employeeId, required String companyId, double? lat, double? lng, String? photoPath}) async {
    await db.into(db.attendanceQueue).insert(AttendanceQueueCompanion.insert(
      employeeId: employeeId,
      companyId: companyId,
      lat: Value(lat),
      lng: Value(lng),
      photoPath: Value(photoPath),
      checkIn: Value(DateTime.now()),
    ));
  }

  Future<int> syncPending() async {
    final pending = await db.pending();
    int ok = 0;
    for (final row in pending) {
      try {
        await api.dio.post('/attendance/check-in', data: {
          'employee_id': row.employeeId,
          'lat': row.lat,
          'lng': row.lng,
          'check_in': row.checkIn?.toIso8601String(),
        });
        await db.markSynced(row.id);
        ok++;
      } catch (_) {}
    }
    return ok;
  }
}
