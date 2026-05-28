// PatientRecordRepository.cs (simplified excerpt showing the bug)
public async Task<bool> SaveAsync(PatientRecord record)
{
    using var connection = new SqlConnection(_connectionString);
    await connection.OpenAsync();

    // BUG: No CommandTimeout set — inherits default of 30 seconds.
    // Long-running sessions accumulate open transactions that block this query.
    using var command = new SqlCommand(
        "UPDATE PatientRecords SET ... WHERE Id = @id",
        connection);
    command.Parameters.AddWithValue("@id", record.Id);

    var rows = await command.ExecuteNonQueryAsync();
    return rows > 0;
}
